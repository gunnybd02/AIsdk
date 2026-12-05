"""The live check of the observation records holds together: for a Codex run and a dsh run, each through its own gateway with
the aisdlc preset, the records say what the gateway's ledger says (calls, tokens by type, cost, tools asked for), carry the
child's tags, and hold no key."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import observe_smoke as smoke  # noqa: E402

RAW = (smoke.OUT / "results.json").read_text(encoding="utf-8")
DATA = json.loads(RAW)
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")


def test_one_run_per_harness_each_did_the_task():
    assert [r["harness"] for r in DATA["runs"]] == list(smoke.RUNS) == ["codex", "dsh"]
    for r in DATA["runs"]:
        assert (r["model"], r["host"]) == smoke.RUNS[r["harness"]][:2]
        assert r["ended"] == "exit 0" and r["made_hello"] and r["ledger"]["calls"] >= 2


def test_the_records_say_what_the_ledger_says():
    for r in DATA["runs"]:
        ledger = r["ledger"]
        assert r["records"]["pl_spans"] == ledger["calls"], "one span per model call"
        fresh = ledger["input_tokens"] - ledger["cache_read_tokens"] - ledger["cache_write_tokens"]
        assert r["usage_tokens"] == {"input": fresh, "output": ledger["output_tokens"], "cache_write": ledger["cache_write_tokens"],
                                     "cache_read": ledger["cache_read_tokens"]}
        assert r["records"]["pl_usage"] == sum(r["usage_rows_by_type"].values())
        assert abs(r["span_cost_usd"] - ledger["cost_usd"]) < 1e-9 and ledger["cost_usd"] > 0
        assert r["record_tools"] == ledger["tool_calls"] and r["record_tools"], "the tools the model asked for, in order"


def test_the_records_carry_the_child_s_tags_and_the_aisdlc_columns():
    for r in DATA["runs"]:
        assert r["sids"] == [f"smoke-{r['harness']}"] and r["plans"] == ["255"] and r["services"] == [r["harness"]]
        usage, span, tool = (r["samples"][t] for t in ("pl_usage", "pl_spans", "act_tool_calls"))
        assert set(usage) == {"table", "sid", "message_id", "token_type", "tokens", "model", "file", "turn", "at"}
        assert span["kind"] == "llm" and span["status"] == "ok" and len(span["uid"]) == 32 and span["at"] > 1_700_000_000_000
        assert usage["message_id"] == span["attrs"]["message"] and span["attrs"]["host"]
        assert set(tool) >= {"sid", "agent", "tool", "service", "plan_id", "uid", "at"}


def test_no_key_is_kept():
    assert not KEY.search(RAW)


def test_one_shared_gateway_kept_each_run_s_records_under_the_sid_its_headers_named():
    shared = DATA["shared"]
    assert shared["gateways"] == 1 and shared["tags_from_headers"] == smoke.HEADERS
    assert shared["sids_seen"] == ["shared-codex", "shared-dsh"], "every record names one of the two runs, none is left without"
    assert sum(sum(r["records"].values()) for r in shared["runs"]) == shared["records"]
    assert sum(r["ledger"]["calls"] for r in shared["runs"]) == shared["ledger_calls"]
    for r in shared["runs"]:
        ledger = r["ledger"]
        assert r["ended"] == "exit 0" and r["made_hello"]
        assert r["sids"] == [f"shared-{r['harness']}"] and r["services"] == [r["harness"]] and r["plans"] == ["256"]
        assert r["records"]["pl_spans"] == ledger["calls"] and r["record_tools"] == ledger["tool_calls"]
        fresh = ledger["input_tokens"] - ledger["cache_read_tokens"] - ledger["cache_write_tokens"]
        assert r["usage_tokens"]["input"] == fresh and r["usage_tokens"]["output"] == ledger["output_tokens"]
        assert abs(r["span_cost_usd"] - ledger["cost_usd"]) < 1e-9
