"""The saved results of the cache proxy experiment hold together: 27 runs, three arms on each commit, arm none straight to
OpenRouter, arm pin on one host only, every call with its host and cost, the total under the budget, no key anywhere."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import cc_replay as cr  # noqa: E402

RAW = (cr.PROXY_OUT / "results.json").read_text(encoding="utf-8")
DATA = json.loads(RAW)
RUNS = DATA["runs"]
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")


def by_arm(arm):
    return [r for r in RUNS if r["arm"] == arm]


def test_there_are_27_runs_three_arms_taking_turns_on_each_commit():
    assert [(r["commit"], r["arm"]) for r in RUNS] == [(c, a) for c, _, a in cr.arm_plan(cr.ARMS)]
    assert [r["label"] for r in RUNS] == [f"{label}:{arm}" for _, label, arm in cr.arm_plan(cr.ARMS)]
    assert DATA["arms"] == list(cr.ARMS) and DATA["pin_host"] == cr.PIN_HOST and DATA["model"] == cr.MODEL


def test_arm_none_went_straight_to_openrouter_and_the_proxy_arms_sent_what_they_should():
    assert all(r["proxy_calls"] == [] and r["system_hash"] is None for r in by_arm("none"))
    for arm in ("key", "pin"):
        for r in by_arm(arm):
            calls = r["proxy_calls"]
            assert calls and all(c["sent_key"] for c in calls), r["label"]
            assert all(c["sent_pin"] == (arm == "pin") for c in calls), r["label"]


def test_every_call_has_its_host_and_cost_and_the_sums_hold():
    for r in RUNS:
        turns = r["per_turn"]
        assert r["turns"] == len(turns) > 0 and all(t["cost"] is not None for t in turns), r["label"]
        assert abs(r["calls_cost_usd"] - sum(t["cost"] for t in turns)) < 1e-6
        assert r["prompt_tokens"] == sum(t["prompt"] for t in turns) and r["cache_read_tokens"] == sum(t["cache_read"] for t in turns)
        assert sum(r["hosts"].values()) == sum(1 for t in turns if t["host"]), r["label"]
        assert r["first_turn_cache_read"] == turns[0]["cache_read"]
        assert r["solved"] == (r["grade"]["commit_tests_passed"] == r["grade"]["commit_tests_total"] > 0 and not r["grade"]["regressions"])


def test_the_pinned_arm_was_answered_by_one_host_and_never_changed_host():
    name = DATA["prices"][cr.PIN_HOST]["name"]
    for r in by_arm("pin"):
        assert set(r["hosts"]) <= {name} and r["host_changes"] == [], r["label"]
        assert {c["host"] for c in r["proxy_calls"] if c["status"] == 200} <= {name}


def test_the_proxy_saw_the_same_calls_the_stream_reports():
    for r in by_arm("key") + by_arm("pin"):
        ok = [c for c in r["proxy_calls"] if c["status"] == 200 and c["cost"] is not None]
        assert abs(sum(c["cost"] for c in ok) - r["calls_cost_usd"]) < 1e-6, r["label"]


def test_the_cost_stays_under_the_budget_and_the_prices_were_kept():
    total = sum(r["calls_cost_usd"] for r in RUNS)
    assert 0 < total < cr.PROXY_BUDGET_USD
    assert DATA["key_usage_after"] >= DATA["key_usage_before"]
    assert cr.PIN_HOST in DATA["prices"] and all({"prompt", "cache_read", "completion"} <= set(p) for p in DATA["prices"].values())


def test_nothing_in_the_results_looks_like_a_key():
    assert not KEY.search(RAW)
