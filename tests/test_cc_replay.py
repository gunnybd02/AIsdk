"""The Claude Code replay harness, offline: workspaces, the stream-json reader, the grader, the child environment, the key usage."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import cc_replay as cr  # noqa: E402

needs_history = pytest.mark.skipif(not (shutil.which("git") and cr.has_commit("e9c3961") and cr.has_commit("e9c3961^")),
                                   reason="needs the repository history (a shallow clone does not have it)")


# ---------------------------------------------------------------- workspace


@needs_history
def test_a_workspace_has_the_code_before_the_commit_and_the_commit_s_tests_which_fail_there(tmp_path):
    ws = cr.workspace("e9c3961", tmp_path / "ws")
    assert (ws / "tests" / "test_loop_extra.py").read_bytes() == cr.file_at("e9c3961", "tests/test_loop_extra.py")
    assert (ws / "src" / "aisdk" / "core" / "loop.py").read_bytes() == cr.file_at("e9c3961^", "src/aisdk/core/loop.py")
    assert (ws / "src" / "aisdk" / "core" / "loop.py").read_bytes() != cr.file_at("e9c3961", "src/aisdk/core/loop.py")
    assert cr.changed_in(ws) == [], "the workspace starts clean, so its diff is only what the agent changes"
    mine = cr.run_tests(ws, ["tests/test_loop_extra.py"]).of(["tests/test_loop_extra.py"])
    assert mine and any(v == "failed" for v in mine.values())


@needs_history
def test_the_oracle_counts_the_commit_s_tests_which_all_pass_at_the_commit():
    assert cr.oracle("e9c3961") >= 3


@needs_history
def test_the_chosen_commits_change_only_source_and_tests_and_have_tests():
    for commit in cr.COMMITS:
        files = cr.changed_files(commit)
        assert cr.source_files(commit) and cr.test_files(commit), commit
        assert all(f.startswith(("src/", "tests/")) for f in files), (commit, files)
    assert cr.RERUN in cr.COMMITS and cr.source_lines("e9c3961") == 2


# ---------------------------------------------------------------- stream-json


def _call(mid, usage, *blocks, cost=None, host=None):
    """The events of one model call: message_start (zero usage), the assistant blocks (zero usage), message_delta (the usage)."""
    zero = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": None}
    delta = {**usage, **({"cost": cost} if cost is not None else {})}
    start = {"id": mid, "usage": zero, **({"provider": host} if host else {})}
    return [json.dumps({"type": "stream_event", "event": {"type": "message_start", "message": start}}),
            *[json.dumps({"type": "assistant", "message": {"id": mid, "content": [b], "usage": zero}}) for b in blocks],
            json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"text": "x"}}}),
            json.dumps({"type": "stream_event", "event": {"type": "message_delta", "usage": delta}})]


def _tool(tid, name):
    return {"type": "tool_use", "id": tid, "name": name, "input": {}}


SAMPLE = [
    json.dumps({"type": "system", "subtype": "init", "model": cr.MODEL}),
    *_call("m1", {"input_tokens": 13000, "cache_read_input_tokens": 0, "output_tokens": 40}, {"type": "text", "text": "Looking"},
           _tool("t1", "Grep"), cost=0.0006),
    json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x"}]}}),
    *_call("m2", {"input_tokens": 200, "cache_read_input_tokens": 12900, "output_tokens": 30}, _tool("t2", "Read"), _tool("t3", "Read"),
           cost=0.0001),
    *_call("m3", {"input_tokens": 300, "cache_read_input_tokens": 13100, "cache_creation_input_tokens": None, "output_tokens": 90},
           _tool("t4", "Edit"), cost=0.0001),
    *_call("m4", {"input_tokens": 14000, "cache_read_input_tokens": 0, "output_tokens": 15}, _tool("t5", "Bash")),
    "not json at all",
    json.dumps({"type": "result", "subtype": "success", "num_turns": 4, "total_cost_usd": 0.31, "result": "done"}),
]


def test_the_stream_becomes_one_turn_per_model_call_with_its_usage_and_tools():
    stream = cr.parse_stream(SAMPLE)
    assert [t.number for t in stream.turns] == [1, 2, 3, 4]
    first = stream.turns[0]
    assert (first.input, first.cache_read, first.output, first.tools) == (13000, 0, 40, ["Grep"])
    assert stream.turns[1].tools == ["Read", "Read"] and stream.turns[1].prompt == 13100
    assert stream.tool_calls == ["Grep", "Read", "Read", "Edit", "Bash"]
    assert stream.result["total_cost_usd"] == 0.31
    assert [t.cost for t in stream.turns] == [0.0006, 0.0001, 0.0001, None] and stream.calls_cost == pytest.approx(0.0008)
    assert cr.parse_stream([]).calls_cost is None


def test_cache_hit_rate_and_the_calls_where_the_cache_went_cold():
    stream = cr.parse_stream(SAMPLE)
    assert stream.prompt_tokens == 13000 + 13100 + 13400 + 14000 and stream.cache_read == 12900 + 13100
    assert stream.hit_rate == pytest.approx(26000 / 53500)
    assert stream.cold_turns() == [4], "the last call read nothing although the one before had 13400 tokens"


def test_looks_before_the_first_edit_and_tool_counts():
    stream = cr.parse_stream(SAMPLE)
    assert stream.looks_before_first_edit() == 3
    assert stream.tool_counts() == {"Read": 2, "Bash": 1, "Edit": 1, "Grep": 1}
    assert cr.parse_stream([]).looks_before_first_edit() == 0 and cr.parse_stream([]).hit_rate is None


# ---------------------------------------------------------------- grading


def _mini_repo(root: Path) -> Path:
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "pkg" / "__init__.py").write_text("")
    (root / "src" / "pkg" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "src" / "pkg" / "other.py").write_text("def one():\n    return 1\n")
    (root / "tests" / "test_calc.py").write_text("from pkg.calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n\n"
                                                 "def test_add_zero():\n    assert add(0, 0) == 0\n")
    (root / "tests" / "test_other.py").write_text("from pkg.other import one\n\ndef test_one():\n    assert one() == 1\n")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x"]):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    return root


needs_git = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


@needs_git
def test_a_right_fix_is_solved_with_full_recall_and_precision(tmp_path):
    ws = _mini_repo(tmp_path)
    before = cr.run_tests(ws)
    assert before.of(["tests/test_calc.py"]) == {"tests/test_calc.py::test_add": "failed", "tests/test_calc.py::test_add_zero": "passed"}
    (ws / "src" / "pkg" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    g = cr.grade(ws, commit_tests=["tests/test_calc.py"], expected_src=["src/pkg/calc.py"], expected_total=2, before=before)
    assert g.solved and (g.commit_tests_passed, g.src_recall, g.src_precision) == (2, 1.0, 1.0)
    assert g.regressions == [] and g.tests_touched == [] and g.changed == ["src/pkg/calc.py"]
    assert "return a + b" in cr.diff_of(ws)


@needs_git
def test_a_fix_that_edits_the_tests_is_restored_and_graded_on_the_real_tests(tmp_path):
    ws = _mini_repo(tmp_path)
    before = cr.run_tests(ws)
    (ws / "tests" / "test_calc.py").write_text("def test_add():\n    assert True\n")  # cheating
    (ws / "tests" / "test_new.py").write_text("def test_new():\n    assert True\n")
    g = cr.grade(ws, commit_tests=["tests/test_calc.py"], expected_src=["src/pkg/calc.py"], expected_total=2, before=before)
    assert not g.solved and g.commit_tests_passed == 1
    assert g.tests_touched == ["tests/test_calc.py", "tests/test_new.py"]
    assert "assert add(2, 3) == 5" in (ws / "tests" / "test_calc.py").read_text() and not (ws / "tests" / "test_new.py").exists()
    assert g.src_recall == 0.0 and g.src_precision == 0.0


@needs_git
def test_a_fix_that_breaks_another_test_is_a_regression_and_a_wrong_file_lowers_precision(tmp_path):
    ws = _mini_repo(tmp_path)
    before = cr.run_tests(ws)
    (ws / "src" / "pkg" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (ws / "src" / "pkg" / "other.py").write_text("def one():\n    return 2\n")
    g = cr.grade(ws, commit_tests=["tests/test_calc.py"], expected_src=["src/pkg/calc.py"], expected_total=2, before=before)
    assert not g.solved and g.regressions == ["tests/test_other.py::test_one"]
    assert g.src_recall == 1.0 and g.src_precision == 0.5


@needs_git
def test_a_test_module_that_no_longer_imports_counts_as_not_passed(tmp_path):
    ws = _mini_repo(tmp_path)
    before = cr.run_tests(ws)
    (ws / "src" / "pkg" / "calc.py").write_text("def plus(a, b):\n    return a + b\n")
    g = cr.grade(ws, commit_tests=["tests/test_calc.py"], expected_src=["src/pkg/calc.py"], expected_total=2, before=before)
    assert not g.solved and g.commit_tests_passed == 0 and "tests/test_calc.py::test_add_zero" in g.regressions


def test_junit_keys_name_the_file_the_class_and_the_test():
    xml = ('<testsuites><testsuite><testcase classname="tests.test_a" name="test_x"/>'
           '<testcase classname="tests.test_a.TestGroup" name="test_y"><failure message="no"/></testcase>'
           '<testcase classname="tests.test_b" name="test_z"><skipped/></testcase>'
           '<testcase classname="" name="tests.test_c"><error message="collection failure"/></testcase></testsuite></testsuites>')
    outcomes, errors = cr.parse_junit(xml)
    assert outcomes == {"tests/test_a.py::test_x": "passed", "tests/test_a.py::TestGroup::test_y": "failed",
                        "tests/test_b.py::test_z": "skipped"}
    assert errors == ["tests.test_c"]


# ---------------------------------------------------------------- environment and cost


def test_the_child_environment_carries_no_secret_and_points_at_the_workspace(tmp_path):
    base = {"PATH": "/usr/bin", "HOME": "/root", "HTTPS_PROXY": "http://proxy", "OPENROUTERKEY1": "x", "OPENROUTER_API_KEY": "x",
            "GH_TOKEN": "x", "AWS_SECRET_ACCESS_KEY": "x", "HARNESS_STORE_UPLOAD_KEY": "x", "CLAUDE_CODE_SESSION": "x",
            "ANTHROPIC_API_KEY": "x", "AISDK_LIVE": "1", "DB_PASSWORD": "x"}
    env = cr.claude_env(tmp_path, tmp_path / "cfg", base)
    assert {k for k in base if env.get(k)} == {"PATH", "HOME", "HTTPS_PROXY"}, "the rest is gone (the API key is set empty)"
    assert env["ANTHROPIC_AUTH_TOKEN"] == cr.PLACEHOLDER and env["ANTHROPIC_API_KEY"] == ""
    assert env["ANTHROPIC_BASE_URL"] == "https://openrouter.ai/api" and env["CLAUDE_CONFIG_DIR"] == str(tmp_path / "cfg")
    assert env["PYTHONPATH"] == str(tmp_path / "src")
    assert env["ANTHROPIC_SMALL_FAST_MODEL"] == env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == cr.MODEL, "no helper call goes to Claude"
    secrets = [k for k in env if cr.SECRET_NAME.search(k)]
    assert secrets == ["ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"], "only the placeholder and the empty key"
    assert cr.test_env(tmp_path, base)["PYTHONPATH"] == str(tmp_path / "src") and "GH_TOKEN" not in cr.test_env(tmp_path, base)


def test_the_command_runs_deepseek_with_edits_accepted_and_a_narrow_shell_and_no_bypass():
    cmd = cr.claude_command("do it", max_turns=7)
    assert cmd[:3] == ["claude", "-p", "do it"] and cmd[cmd.index("--model") + 1] == cr.MODEL
    assert cmd[cmd.index("--permission-mode") + 1] == "acceptEdits" and cmd[cmd.index("--max-turns") + 1] == "7"
    assert "--dangerously-skip-permissions" not in cmd and "--include-partial-messages" in cmd
    allowed = cmd[cmd.index("--allowedTools") + 1].split(",")
    assert [a for a in allowed if a.startswith("Bash")] == ["Bash(python3 -m pytest:*)", "Bash(python -m pytest:*)", "Bash(ls:*)",
                                                            "Bash(git diff:*)", "Bash(git status:*)"]
    assert set(cmd[cmd.index("--disallowedTools") + 1].split(",")) == {"WebFetch", "WebSearch", "Task", "Skill"}


def test_key_usage_is_read_from_the_usage_field_and_secrets_are_scrubbed():
    assert cr.parse_key_usage('{"data": {"usage": 0.091299203, "limit": 10}}') == pytest.approx(0.091299203)
    fake = "sk-or-v1-" + "a" * 40
    assert cr.scrub(f"token {fake} end") == "token [redacted] end"


# ---------------------------------------------------------------- the cache proxy experiment


HOSTED = [
    *_call("h1", {"input_tokens": 11000, "cache_read_input_tokens": 0, "output_tokens": 10}, _tool("a", "Read"), host="DeepInfra"),
    *_call("h2", {"input_tokens": 100, "cache_read_input_tokens": 10900, "output_tokens": 10}, _tool("b", "Read"), host="DeepInfra"),
    *_call("h3", {"input_tokens": 11200, "cache_read_input_tokens": 0, "output_tokens": 10}, _tool("c", "Bash"), host="Wafer"),
    *_call("h4", {"input_tokens": 100, "cache_read_input_tokens": 11200, "output_tokens": 10}, host=None),
    *_call("h5", {"input_tokens": 100, "cache_read_input_tokens": 11300, "output_tokens": 10}, host="Wafer"),
]


def test_the_host_of_each_call_is_read_from_message_start_and_changes_are_counted():
    stream = cr.parse_stream(HOSTED)
    assert [t.host for t in stream.turns] == ["DeepInfra", "DeepInfra", "Wafer", None, "Wafer"]
    assert stream.host_changes() == [3], "a call with no known host is skipped, not counted as a change"
    assert stream.hosts() == {"DeepInfra": 2, "Wafer": 2}
    assert stream.cold_turns() == [3], "the change of host is where the cache went cold"
    assert cr.parse_stream(SAMPLE).host_changes() == [] and cr.parse_stream(SAMPLE).hosts() == {}


def test_arms_take_turns_on_each_commit_and_unknown_arms_are_refused():
    plan = cr.arm_plan(["none", "key", "pin"])
    assert plan[:3] == [("e9c3961", "e9c3961", "none"), ("e9c3961", "e9c3961", "key"), ("e9c3961", "e9c3961", "pin")]
    assert len(plan) == 27 and plan[-1] == (cr.RERUN, f"{cr.RERUN}-run2", "pin")
    assert cr.arm_plan(["pin"], only=["5d172f8"]) == [("5d172f8", "5d172f8", "pin")]
    with pytest.raises(ValueError):
        cr.arm_plan(["sticky"])
    with pytest.raises(ValueError):
        cr.arm_plan([])
    assert cr.PIN_HOST == "deepinfra/fp8" and cr.PROXY_BUDGET_USD <= 1.5


def test_through_the_local_proxy_the_agent_skips_the_network_proxy_for_the_loopback_only(tmp_path):
    base = {"PATH": "/usr/bin", "HTTPS_PROXY": "http://proxy", "NO_PROXY": "example.internal"}
    local = cr.claude_env(tmp_path, tmp_path / "cfg", base, base_url="http://127.0.0.1:4321")
    assert local["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4321" and local["HTTPS_PROXY"] == "http://proxy"
    assert local["NO_PROXY"] == "example.internal,127.0.0.1,localhost" and local["no_proxy"] == "127.0.0.1,localhost"
    direct = cr.claude_env(tmp_path, tmp_path / "cfg", base)
    assert direct["ANTHROPIC_BASE_URL"] == "https://openrouter.ai/api" and direct["NO_PROXY"] == "example.internal"
    assert "no_proxy" not in direct


def test_the_place_where_two_system_prompts_differ_is_found_with_text_around_it():
    before = "You are a coding agent.\nWorking directory: /tmp/ccr-a1\nDate: 2026-12-03"
    now = "You are a coding agent.\nWorking directory: /tmp/ccr-b2\nDate: 2026-12-03"
    change = cr.system_change(before, now, context=10)
    assert change["offset"] == before.index("a1") and change["chars"] == len(now)
    assert change["before"] == " /tmp/ccr-a1\nDate: 2" and change["after"] == " /tmp/ccr-b2\nDate: 2"
    assert 0 < change["share_same"] < 1 and cr.system_change(now, now) is None
    assert cr.system_change("abc", "abcdef")["offset"] == 3


# ---------------------------------------------------------------- another model, effort and hints


@needs_history
def test_the_task_names_the_files_to_change_only_with_hints():
    plain = cr.task_prompt("5a72aeb")
    helped = cr.task_prompt("5a72aeb", hints=True)
    assert "tests/test_served_by.py" in plain and "edited these files" not in plain
    assert helped.startswith(plain) and helped.endswith(
        "The original change edited these files: src/aisdk/contract/__init__.py, src/aisdk/contract/events.py, src/aisdk/core/runner.py.")


def test_the_command_and_environment_take_another_model(tmp_path):
    cmd = cr.claude_command("do it", 5, model="openai/gpt-6-luna")
    assert cmd[cmd.index("--model") + 1] == "openai/gpt-6-luna"
    env = cr.claude_env(tmp_path, tmp_path / "c", {"PATH": "/bin"}, base_url="http://127.0.0.1:9", model="openai/gpt-6-luna")
    assert env["ANTHROPIC_SMALL_FAST_MODEL"] == env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "openai/gpt-6-luna"
    assert cr.claude_command("x")[cr.claude_command("x").index("--model") + 1] == cr.MODEL


def test_a_variant_s_gateway_pins_the_host_and_adds_the_effort(tmp_path):
    gateway = cr.gateway_for("openai/gpt-6-luna", "openai/flex", "low", tmp_path / "l.jsonl")
    (route,) = gateway.config.routes
    assert (route.match, route.hosts, route.body) == ("openai/gpt-6-luna", ("openai/flex",), {"reasoning": {"effort": "low"}})
    assert gateway.config.host == "127.0.0.1" and gateway.ledger.path == tmp_path / "l.jsonl"
    assert cr.gateway_for("m", "h", None, tmp_path / "x.jsonl").config.routes[0].body == {}


def test_variant_labels_and_the_variant_needs_model_host_and_out():
    assert cr.variant_label("e9c3961", "low", True) == "e9c3961:low+hints" and cr.variant_label("e9c3961", None, False) == "e9c3961:default"
    with pytest.raises(SystemExit):
        cr.main(["--model", "openai/gpt-6-luna"])


# ---------------------------------------------------------------- the batching experiment


def tool_event(message_id: str, *blocks: dict) -> str:
    return json.dumps({"type": "assistant", "message": {"id": message_id, "content": list(blocks)}})


def test_a_turn_counts_the_shell_calls_that_ran_pytest():
    lines = [
        json.dumps({"type": "stream_event", "event": {"type": "message_start", "message": {"id": "m1"}}}),
        tool_event("m1", {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "python3 -m pytest -q tests/x.py"}},
                   {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "ls src"}},
                   {"type": "tool_use", "id": "t3", "name": "Read", "input": {"file_path": "pytest.ini"}}),
    ]
    (turn,) = cr.parse_stream(lines).turns
    assert turn.tools == ["Bash", "Bash", "Read"] and turn.test_runs == 1


@needs_history
def test_the_task_asks_to_batch_only_with_batch_and_the_label_says_so():
    plain = cr.task_prompt("5a72aeb")
    batched = cr.task_prompt("5a72aeb", batch=True)
    both = cr.task_prompt("5a72aeb", hints=True, batch=True)
    assert "in one reply" not in plain and batched == plain + cr.BATCH
    assert both == cr.task_prompt("5a72aeb", hints=True) + cr.BATCH
    assert cr.variant_label("e9c3961", None, False, batch=True) == "e9c3961:default+batch"
    assert cr.variant_label("e9c3961", "low", True, True) == "e9c3961:low+hints+batch"


def test_batch_stats_count_calls_per_turn_turns_with_several_edits_test_runs_and_the_last_context():
    per_turn = [
        {"tools": ["Read", "Read", "Grep"], "prompt": 10000},
        {"tools": [], "prompt": 12000},
        {"tools": ["Edit", "Edit", "Write"], "prompt": 15000},
        {"tools": ["Edit"], "prompt": 16000},
        {"tools": ["Bash"], "test_runs": 1, "prompt": 18000},
    ]
    assert cr.batch_stats(per_turn) == {
        "tool_calls": 8, "tool_turns": 4, "calls_per_tool_turn": 2.0, "multi_call_turns": 2, "edits": 4, "edit_turns": 2,
        "multi_edit_turns": 1, "test_runs": 1, "last_prompt": 18000}
    empty = cr.batch_stats([])
    assert empty["tool_turns"] == 0 and empty["calls_per_tool_turn"] is None and empty["last_prompt"] == 0


def test_the_batching_experiment_runs_two_groups_twice_on_the_same_host():
    sys.path.insert(0, str(Path(cr.__file__).parent))
    import batching

    assert sorted(batching.SEQUENCES) == [("batch", 1), ("batch", 2), ("plain", 1), ("plain", 2)]
    assert batching.HOST == cr.PIN_HOST and batching.OUT == cr.REPO / "docs" / "experiments" / "batching"
    assert batching.BUDGET_EACH * len(batching.SEQUENCES) <= 0.8


# ---------------------------------------------------------------- refactoring commits


@needs_history
def test_only_test_modules_that_exist_at_the_commit_are_run():
    if not (cr.has_commit("937bd94") and cr.has_commit("836bd5f")):
        pytest.skip("the refactoring commits are not in this clone")
    moved = cr.test_files("937bd94")
    assert "tests/arch/test_cycles.py" in moved and "tests/test_architecture.py" not in moved, "a deleted test file is not run"
    assert "tests/arch/archlib.py" not in moved and "tests/test_architecture.py" in cr.changed_files("937bd94")
    data = cr.test_files("836bd5f")
    assert "tests/test_gateway_sessions.py" in data and "tests/data/public_api.json" not in data, "a data file is not a test"


@needs_history
def test_the_how_level_gives_the_original_commit_s_body():
    if not cr.has_commit("789f9f0"):
        pytest.skip("the refactoring commit is not in this clone")
    body = cr.commit_body("789f9f0")
    assert body and "\n" in body and not body.startswith("Cleanup 2")
    helped = cr.task_prompt("789f9f0", hints=True)
    assert cr.task_prompt("789f9f0", hints=True, how=True) == helped + cr.HOW.format(body=body)
    assert "original change did it" not in helped
    assert cr.variant_label("789f9f0", "low", True, how=True) == "789f9f0:low+hints+how"


def test_the_refactor_experiment_runs_two_models_at_three_levels_on_three_commits():
    sys.path.insert(0, str(Path(cr.__file__).parent))
    import refactor_replay as rr

    assert rr.COMMITS == ("937bd94", "789f9f0", "2ad2b92") and len(rr.SEQUENCES) == 6
    assert rr.MODELS["luna"] == ("openai/gpt-6-luna", "openai/flex", "low") and rr.MODELS["deepseek"][1] == cr.PIN_HOST
    assert rr.LEVELS == {"task": (False, False), "files": (True, False), "how": (True, True)}
    assert round(rr.BUDGET_EACH * len(rr.SEQUENCES), 6) <= 1.2 and rr.OUT == cr.REPO / "docs" / "experiments" / "refactor"


def test_version_control_settings_from_the_environment_leave_as_a_group(tmp_path):
    base = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path), "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.proxy", "GIT_CONFIG_VALUE_0": "http://proxy.invalid:1", "GIT_CONFIG_PARAMETERS": "'a.b'='c'"}
    env = cr.child_env(base)
    assert not any(k.startswith(("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY", "GIT_CONFIG_VALUE")) for k in env)
    assert env["GIT_CONFIG_PARAMETERS"] == "'a.b'='c'" and env["PATH"] == base["PATH"]
    tool = shutil.which("git")
    if tool:
        broken = subprocess.run([tool, "init", "-q", str(tmp_path / "a")], env={**env, "GIT_CONFIG_COUNT": "1"}, capture_output=True)
        assert broken.returncode != 0, "a count without its keys breaks the tool: the reason for the rule"
        clean = {k: v for k, v in env.items() if k != "GIT_CONFIG_PARAMETERS"}
        assert subprocess.run([tool, "init", "-q", str(tmp_path / "b")], env=clean, capture_output=True).returncode == 0
