"""The Codex cut-stream experiment: its runner keeps only numbers and event names per call, and sets the ledger against what the
key was really charged."""
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import codex_unfinished as cu  # noqa: E402
import harness_replay as hr  # noqa: E402

from aisdk.contract import GatewayCall  # noqa: E402


def call(**kw):
    return GatewayCall(**{"ts": 100.0, "wire": "responses", "path": "/v1/responses", "status": 200, "stream": True, **kw})


def test_each_kept_call_is_numbers_and_event_names_only():
    calls = [call(stream_end="complete", last_event="response.completed", cost_usd=0.001, input_tokens=10, agent="You are Codex"),
             call(ts=102.5, stream_end="harness_closed", last_event="response.output_text.delta", error=None)]
    first, second = hr.call_entries(calls)
    assert set(first) == {"at_s", *hr.CALL_FIELDS} and "agent" not in first and "error" not in first
    assert (first["at_s"], second["at_s"], second["stream_end"], second["cost_usd"]) == (0.0, 2.5, "harness_closed", None)
    numbers = hr.ledger_numbers(calls)
    assert (numbers["unfinished"], numbers["stream_ends"], numbers["unpriced"]) == (1, {"complete": 1, "harness_closed": 1}, 1)


def test_the_ledger_is_set_against_the_key_and_unpriced_calls_are_split_by_how_they_ended():
    ledger = [{"status": 200, "cost_usd": 0.002, "stream_end": "complete", "last_event": "response.completed"},
              {"status": 200, "cost_usd": None, "stream_end": "harness_closed", "last_event": "response.output_text.delta"},
              {"status": 200, "cost_usd": None, "stream_end": "harness_closed", "last_event": "response.created"},
              {"status": 400, "cost_usd": None, "stream_end": None, "last_event": None}]
    got = cu.compare({"cost_usd": 0.002, "ledger": ledger}, 1.0, 1.0035)
    assert got == {"key_charged_usd": 0.0035, "ledger_cost_usd": 0.002, "gap_usd": 0.0015, "unpriced_by_end": {"harness_closed": 2},
                   "unpriced_last_events": ["response.created", "response.output_text.delta"]}
    assert json.dumps(got)


# ---------------------------------------------------------------- the saved results

RAW = (cu.OUT / "results.json").read_text(encoding="utf-8")
DATA = json.loads(RAW)
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")


def test_the_results_hold_no_key_and_no_model_output():
    assert not KEY.search(RAW) and "stdout_tail" not in RAW


def test_run_one_at_a_time_every_stream_closed_and_every_call_had_a_cost():
    runs = DATA["runs"]
    assert [[r["harness"], r["commit"]] for r in runs] == [list(x) for x in cu.RUNS] == DATA["runs_planned"]
    for r in runs:
        assert r["solved"] and r["unpriced"] == 0 and r["unfinished"] == 0 and r["stream_ends"] == {"complete": r["calls"]}
        answered = [c for c in r["ledger"] if c["status"] < 400]  # the refused calls (400) are kept apart, as in every report
        assert len(answered) == r["calls"] and all(c["cost_usd"] for c in answered)
    assert {h for r in runs if r["harness"] == "codex" for h in r["hosts"]} == {"tier:flex"}
    # one run at a time the key's usage settles late, so a run's charge drifts into the next; over the four runs it matches
    assert abs(DATA["key_charged_usd"] - DATA["ledger_cost_usd"]) < 0.05 * DATA["ledger_cost_usd"]
    assert DATA["key_charged_usd"] == pytest.approx(sum(r["key_charged_usd"] for r in runs), abs=1e-9)


def test_under_load_the_unpriced_calls_are_empty_refusals_that_cost_nothing():
    together = DATA["together"]
    runs = together["runs"]
    assert [r["commit"] for r in runs] == together["commits"] == list(cu.TOGETHER) and len(runs) == 8
    calls = [c for r in runs for c in r["ledger"]]
    unpriced = [c for c in calls if c["cost_usd"] is None]
    assert unpriced and all(c["host"] == "tier:auto" and c["stream_end"] == "complete" and c["input_tokens"] == 0
                            and c["output_tokens"] == 0 and c["seconds"] < 2 for c in unpriced)
    assert all(c["host"] == "tier:flex" for c in calls if c["cost_usd"] is not None)
    assert together["unpriced_by_end"] == {"complete": len(unpriced)}
    assert together["key_charged_usd"] == pytest.approx(together["ledger_cost_usd"], abs=1e-6), "the key paid nothing more"
    refused = [r for r in runs if r["unpriced"]]
    assert all(r["calls"] == r["unpriced"] and not r["solved"] for r in refused), "a run refused every time gave up"
