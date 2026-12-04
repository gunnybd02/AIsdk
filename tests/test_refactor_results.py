"""The saved results of the refactoring experiment hold together: 18 replays (two models, three levels of guidance, three
refactoring commits), each model on its own pinned host, each level with the right task, the total under the budget, no key."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import cc_replay as cr  # noqa: E402
import refactor_replay as rr  # noqa: E402

RAW = (rr.OUT / "results.json").read_text(encoding="utf-8")
DATA = json.loads(RAW)
RUNS = DATA["runs"]
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")
HOST_NAMES = {"luna": {"OpenAI"}, "deepseek": {"DeepInfra"}}


def test_there_are_18_runs_two_models_three_levels_three_commits():
    expected = {(c, name, level) for c in rr.COMMITS for name, level in rr.SEQUENCES}
    assert {(r["commit"], r["agent"], r["level"]) for r in RUNS} == expected and len(RUNS) == 18
    assert DATA["commits"] == list(rr.COMMITS)


def test_each_run_is_its_model_on_its_host_at_its_level():
    for r in RUNS:
        model, host, effort = rr.MODELS[r["agent"]]
        hints, how = rr.LEVELS[r["level"]]
        assert r["host"] == host and r["effort"] == effort and r["hints"] == hints and r["how"] == how, r["label"]
        assert r["model"] == (None if model == cr.MODEL else model)
        assert r["label"] == cr.variant_label(r["commit"], effort, hints, False, how)
        assert set(r["hosts"]) <= HOST_NAMES[r["agent"]], (r["label"], r["hosts"])


def test_every_run_has_its_numbers_and_its_grade():
    for r in RUNS:
        g = r["grade"]
        assert r["turns"] == len(r["per_turn"]) and r["calls_cost_usd"] is not None, r["label"]
        assert abs(r["calls_cost_usd"] - sum(t["cost"] or 0 for t in r["per_turn"])) < 1e-6
        assert r["solved"] == (g["commit_tests_total"] > 0 and g["commit_tests_passed"] == g["commit_tests_total"] and not g["regressions"])
        assert r["batching"] == cr.batch_stats(r["per_turn"])


def test_the_total_is_the_sum_and_stays_under_the_budget():
    total = sum(r["calls_cost_usd"] for r in RUNS)
    assert abs(total - DATA["total_cost_usd"]) < 1e-6 and total < 1.2
    for name, level in rr.SEQUENCES:
        assert sum(r["calls_cost_usd"] for r in RUNS if (r["agent"], r["level"]) == (name, level)) < rr.BUDGET_EACH + 0.05


def test_nothing_in_the_results_looks_like_a_key():
    assert not KEY.search(RAW)
