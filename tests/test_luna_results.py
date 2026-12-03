"""The saved results of the GPT-6 Luna runs hold together: 24 replays (three variants on eight commits) through the gateway pinned
to the flex host, and four assistant runs with the cost split by model and agent; under the budget, no key anywhere."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import cc_replay as cr  # noqa: E402
import luna_assistant as la  # noqa: E402

RAW = (la.OUT / "results.json").read_text(encoding="utf-8")
DATA = json.loads(RAW)
RUNS = DATA["runs"]
ASSIST_RAW = (la.OUT / "assistant.json").read_text(encoding="utf-8")
ASSIST = json.loads(ASSIST_RAW)
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")


def test_there_are_24_runs_three_variants_on_the_eight_commits():
    expected = {(c, e, h) for c in cr.COMMITS for e, h in la.VARIANTS}
    assert {(r["commit"], r["effort"], r["hints"]) for r in RUNS} == expected and len(RUNS) == 24
    assert all(r["model"] == la.LUNA for r in RUNS) and DATA["host"] == la.LUNA_HOST
    assert all(r["label"] == cr.variant_label(r["commit"], r["effort"], r["hints"]) for r in RUNS)


def test_every_run_has_its_numbers_and_luna_answered_on_the_flex_host():
    for r in RUNS:
        g = r["grade"]
        assert r["turns"] == len(r["per_turn"]) and r["calls_cost_usd"] is not None, r["label"]
        assert abs(r["calls_cost_usd"] - sum(t["cost"] or 0 for t in r["per_turn"])) < 1e-6
        assert r["solved"] == (g["commit_tests_total"] > 0 and g["commit_tests_passed"] == g["commit_tests_total"] and not g["regressions"])
        assert set(r["hosts"]) <= {"OpenAI"}, (r["label"], r["hosts"])


def test_the_total_is_the_sum_and_stays_under_the_budget():
    total = sum(r["calls_cost_usd"] for r in RUNS)
    assert abs(total - DATA["total_cost_usd"]) < 1e-6
    assert total + ASSIST["total_cost_usd"] < 2.0


def test_the_assistant_runs_are_claude_alone_and_claude_leading_luna_on_two_commits():
    runs = ASSIST["runs"]
    assert [(r["commit"], r["mode"]) for r in runs] == [(c, m) for c in la.ASSISTANT_COMMITS for m in ("alone", "lead+luna")]
    for r in runs:
        assert abs(r["cost_usd"] - sum(v["cost"] for v in r["by_model"].values())) < 1e-6, r
        assert abs(r["cost_usd"] - sum(a["cost"] for a in r["agents"])) < 1e-6
        assert r["claude_cost_usd"] + r["luna_cost_usd"] <= r["cost_usd"] + 1e-8  # each number is rounded to 9 places
    alone = [r for r in runs if r["mode"] == "alone"]
    assert all(r["luna_cost_usd"] < r["cost_usd"] for r in alone), "alone, Claude does the work (Luna only answers helper calls)"
    assert abs(ASSIST["total_cost_usd"] - sum(r["cost_usd"] for r in runs)) < 1e-6
    for r in runs:
        if r["mode"] == "lead+luna":
            assert r["luna_cost_usd"] > 0 and any(a["models"] == ["openai/gpt-6-luna"] for a in r["agents"]), "the subagent ran on Luna"


def test_the_refused_calls_are_claude_code_s_deferred_tools_that_only_anthropic_models_take():
    reasons = {e for r in RUNS for e in r["gateway_errors"]}
    assert reasons and all(e.startswith("400: Deferred custom tools are only supported on Anthropic models") for e in reasons)
    assert all(len(r["gateway_errors"]) == 3 for r in RUNS)


def test_nothing_in_the_results_looks_like_a_key():
    assert not KEY.search(RAW) and not KEY.search(ASSIST_RAW)
