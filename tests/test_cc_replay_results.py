"""The saved results of the real replays hold together: nine runs with every field, the real cost under the budget, and a patch
per run that matches the files the run says it changed and holds no key."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import cc_replay as cr  # noqa: E402

DATA = json.loads((cr.OUT / "results.json").read_text(encoding="utf-8"))
RUNS = DATA["runs"]
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")


def test_there_are_nine_runs_the_eight_commits_then_the_rerun():
    assert [r["label"] for r in RUNS] == [*cr.COMMITS, f"{cr.RERUN}-run2"]
    assert [r["commit"] for r in RUNS] == [*cr.COMMITS, cr.RERUN]
    assert DATA["model"] == cr.MODEL


def test_every_run_has_its_numbers_and_they_are_consistent():
    for r in RUNS:
        g = r["grade"]
        assert r["turns"] == len(r["per_turn"]) and r["seconds"] > 0 and r["cost_usd"] >= 0, r["label"]
        assert r["prompt_tokens"] == sum(t["prompt"] for t in r["per_turn"])
        assert r["cache_read_tokens"] == sum(t["cache_read"] for t in r["per_turn"])
        assert r["output_tokens"] == sum(t["output"] for t in r["per_turn"])
        if r["prompt_tokens"]:
            assert abs(r["hit_rate"] - r["cache_read_tokens"] / r["prompt_tokens"]) < 1e-3
        assert r["solved"] == (g["commit_tests_total"] > 0 and g["commit_tests_passed"] == g["commit_tests_total"] and not g["regressions"])
        assert 0 <= g["src_recall"] <= 1 and 0 <= g["src_precision"] <= 1
        assert g["expected_src"] == sorted(cr.source_files(r["commit"])) if cr.has_commit(r["commit"]) else True
        assert r["baseline_commit_tests_passed"] < g["commit_tests_total"], "the task was not already done"


def test_the_real_cost_adds_up_and_stays_under_the_budget():
    total = sum(r["cost_usd"] for r in RUNS)
    assert abs(total - DATA["total_cost_usd"]) < 1e-6
    assert 0 < total < cr.BUDGET_USD


def test_the_cost_of_every_call_is_in_the_stream_and_agrees_with_the_key_overall():
    """Two real measures: OpenRouter's cost on each call (in the stream) and the key's usage before and after. The key lags by a
    few seconds, so one run's difference can miss the tail of its spend; over all runs the two stay close."""
    for r in RUNS:
        assert r["calls_cost_usd"] is not None and all(t["cost"] is not None for t in r["per_turn"]), r["label"]
        assert abs(r["calls_cost_usd"] - sum(t["cost"] for t in r["per_turn"])) < 1e-6
    calls, key = sum(r["calls_cost_usd"] for r in RUNS), DATA["total_cost_usd"]
    assert 0.8 < calls / key < 1.5 and calls < cr.BUDGET_USD
    assert sum(r["claude_code_cost_usd"] for r in RUNS) > 10 * calls, "Claude Code's own figure prices DeepSeek as Claude"


def test_each_patch_exists_holds_no_key_and_names_exactly_the_source_files_the_run_changed():
    for r in RUNS:
        patch = (cr.OUT / f"{r['label']}.patch").read_text(encoding="utf-8")
        assert not KEY.search(patch), r["label"]
        in_patch = sorted(set(re.findall(r"^diff --git a/(\S+) b/", patch, re.M)))
        assert in_patch == sorted(f for f in r["grade"]["changed"] if f.startswith("src/")), r["label"]


def test_the_results_file_holds_no_key():
    assert not KEY.search((cr.OUT / "results.json").read_text(encoding="utf-8"))
