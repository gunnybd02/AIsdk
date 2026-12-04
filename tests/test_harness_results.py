"""The saved results of the harness experiment hold together: 44 runs (four arms on eleven commits), each arm's harness, model,
host and effort as the runner sets them, every number from the gateway's ledger, and the grading the report uses explained.

The strict grade is the one each run recorded. The fair grade differs on two points, both of the measuring set-up and not of the
models: the oracle of 2ad2b92 ran on a tree that was not a repository, so one test that needs a repository was skipped there
and passed in every workspace (420 against 419); and one MCP test fails on its own when many copies run at once (shown by
running it alone, eight at a time), so it is not counted as a regression."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import harness_experiment as he  # noqa: E402
import harnesses as hs  # noqa: E402

RAW = (he.OUT / "results.json").read_text(encoding="utf-8")
DATA = json.loads(RAW)
RUNS = DATA["runs"]
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")
FLAKY = "tests/test_mcp.py::test_a_server_that_dies_in_the_middle_of_a_call_turns_the_call_into_an_error"


def fair(run: dict) -> bool:
    g = run["grade"]
    return g["commit_tests_passed"] >= g["commit_tests_total"] > 0 and not [x for x in g["regressions"] if x != FLAKY]


def test_there_are_44_runs_four_arms_on_eleven_commits():
    assert {(r["arm"], r["commit"]) for r in RUNS} == set(he.jobs()) and len(RUNS) == 44
    assert DATA["commits"] == list(he.COMMITS) and len(he.COMMITS) == 11
    assert DATA["versions"] == {name: h.version for name, h in hs.HARNESSES.items()}


def test_each_run_is_its_arm_s_harness_model_host_and_effort():
    for r in RUNS:
        harness, model, host, effort = he.ARMS[r["arm"]]
        assert (r["harness"], r["model"], r["host"], r["effort"], r["wire"]) == (harness, model, host, effort,
                                                                                 hs.HARNESSES[harness].wire), r["arm"]
        assert r["ended"] == "exit 0" and r["calls"] > 0 and r["cost_usd"] > 0, (r["arm"], r["commit"])


def test_deepseek_was_served_by_its_pinned_host_and_luna_by_openai():
    for r in RUNS:
        hosts = set(r["hosts"])
        if r["model"] == he.ARMS["deepseek-dsh"][1]:
            assert hosts == {"DeepInfra"}, (r["arm"], r["commit"], hosts)
        else:
            assert hosts <= {"OpenAI", "tier:flex", "tier:auto", "?"}, (r["arm"], r["commit"], hosts)


def test_every_unpriced_codex_call_is_one_whose_stream_never_reached_its_completed_event():
    for r in RUNS:
        if r["arm"] == "luna-codex":
            assert r["unpriced"] == r["hosts"].get("tier:auto", 0) + r["hosts"].get("?", 0), r["commit"]
    assert sum(r["unpriced"] for r in RUNS if r["arm"] == "luna-codex") == 25


def test_the_strict_failures_are_the_two_set_up_problems_and_every_run_passes_the_fair_grade():
    strict = {(r["arm"], r["commit"]) for r in RUNS if not r["solved"]}
    for r in RUNS:
        if not r["solved"]:
            g = r["grade"]
            assert g["commit_tests_passed"] == g["commit_tests_total"] + 1 or g["regressions"] == [FLAKY], (r["arm"], r["commit"])
    assert {c for _, c in strict} == {"2ad2b92", "e9c3961"} and len(strict) == 5
    assert all(fair(r) for r in RUNS)


def test_the_only_refused_calls_are_the_deferred_tools_the_anthropic_wire_cli_tries_on_luna():
    for r in RUNS:
        for failed in r["failed_calls"]:
            assert r["arm"] == "luna-cli" and "Deferred custom tools" in failed, (r["arm"], failed)


def test_the_total_is_the_sum_and_nothing_looks_like_a_key():
    assert abs(sum(r["cost_usd"] for r in RUNS) - DATA["total_cost_usd"]) < 1e-6 and DATA["total_cost_usd"] < 1.5
    assert not KEY.search(RAW)
