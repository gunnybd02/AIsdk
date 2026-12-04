"""The saved results of the batching experiment hold together: 32 replays (two groups, two repetitions, eight commits) of the
same model pinned to the same host, the two groups told apart only by the batching sentence of the task, each run with its
batching numbers, the total under the budget, no key anywhere."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import batching  # noqa: E402
import cc_replay as cr  # noqa: E402

RAW = (batching.OUT / "results.json").read_text(encoding="utf-8")
DATA = json.loads(RAW)
RUNS = DATA["runs"]
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")


def test_there_are_32_runs_two_groups_twice_on_the_eight_commits():
    expected = {(c, g, r) for c in cr.COMMITS for g, r in batching.SEQUENCES}
    assert {(r["commit"], r["group"], r["rep"]) for r in RUNS} == expected and len(RUNS) == 32
    assert DATA["model"] == cr.MODEL and DATA["host"] == batching.HOST and DATA["groups"]["batch"] == cr.BATCH.strip()


def test_the_groups_differ_only_by_the_batching_sentence():
    for r in RUNS:
        assert r["batch"] == (r["group"] == "batch") and r["hints"] is False and r["effort"] is None
        assert r["label"] == cr.variant_label(r["commit"], None, False, r["batch"])
        assert set(r["hosts"]) == {"DeepInfra"}, (r["label"], r["hosts"])


def test_every_run_has_its_numbers_and_its_batching_stats_match_its_turns():
    for r in RUNS:
        g = r["grade"]
        assert r["turns"] == len(r["per_turn"]) and r["calls_cost_usd"] is not None, r["label"]
        assert abs(r["calls_cost_usd"] - sum(t["cost"] or 0 for t in r["per_turn"])) < 1e-6
        assert r["solved"] == (g["commit_tests_total"] > 0 and g["commit_tests_passed"] == g["commit_tests_total"] and not g["regressions"])
        assert r["batching"] == cr.batch_stats(r["per_turn"]), r["label"]


def test_the_total_is_the_sum_and_stays_under_the_budget():
    total = sum(r["calls_cost_usd"] for r in RUNS)
    assert abs(total - DATA["total_cost_usd"]) < 1e-6 and total < 0.8
    for group, rep in batching.SEQUENCES:
        assert sum(r["calls_cost_usd"] for r in RUNS if (r["group"], r["rep"]) == (group, rep)) < batching.BUDGET_EACH + 0.03


def test_nothing_in_the_results_looks_like_a_key():
    assert not KEY.search(RAW)
