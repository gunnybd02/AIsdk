"""A live check of the gateway's observation records: one small task through Codex (GPT-6 Luna, flex) and one through the
DeepSeek harness (DeepSeek, one pinned host), each through its own gateway with observe = 1 and the aisdlc preset, as AISDLC
would run a child. The records are set against the gateway's own ledger.

    python3 tests/experiments/observe_smoke.py            # -> docs/experiments/observe-smoke/results.json
    python3 tests/experiments/observe_smoke.py --shared   # adds one gateway for both runs, each naming itself by header

Only counts, token sums, tool names and one record of each table are kept: no prompt, no answer.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc_replay as cr  # noqa: E402
import harness_replay as hr  # noqa: E402
import harnesses as hs  # noqa: E402

OUT = cr.REPO / "docs" / "experiments" / "observe-smoke"
TASK = ("Create a file hello.py whose main() prints 'hello, observe', run it with python to check it, then list the folder. "
        "Keep it short.")
RUNS = {"codex": ("openai/gpt-6-luna", "openai/flex", "low"), "dsh": (cr.MODEL, cr.PIN_HOST, None)}
TAGS = {"sid": "${AISDLC_SID}", "plan": "${AISDLC_PLAN}", "service": "${AISDLC_SERVICE}"}
HEADERS = {"sid": "X-AISDLC-SID", "plan": "X-AISDLC-Plan", "service": "X-AISDLC-Service"}


def observed(harness_name: str) -> dict:
    """One task through ``harness_name`` with the gateway's observation records on; what the records and the ledger say."""
    from aisdk.config_loader import gateway_config_from_dict
    from aisdk.core.gateway import read_ledger
    from aisdk.gateway import Gateway

    model, host, effort = RUNS[harness_name]
    harness = hs.HARNESSES[harness_name]
    hr.HOMES.mkdir(parents=True, exist_ok=True)
    home, ws = (Path(tempfile.mkdtemp(prefix=f"{harness_name}-{p}-", dir=hr.HOMES)) for p in ("home", "ws"))
    folder = Path(tempfile.mkdtemp(prefix="observe-"))
    route = {"match": model, "hosts": [host], **({"body": {"reasoning": {"effort": effort}}} if effort else {})}
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "ledger": str(folder / "ledger.jsonl"), "routes": [route],
                                       "observe": 1, "observe_output": {"sink": str(folder / "observe.jsonl"), "preset": "aisdlc",
                                                                        "tags": TAGS}})
    environ = {"AISDLC_SID": f"smoke-{harness_name}", "AISDLC_PLAN": "255", "AISDLC_SERVICE": harness_name}
    try:
        with Gateway(config, environ=environ) as gateway:
            env = hr.harness_env(harness, ws, home, gateway.base_url, model, effort)
            started = time.monotonic()
            try:
                done = subprocess.run(harness.command(TASK, model, ws), cwd=ws, env=env, capture_output=True, text=True,
                                      timeout=600, stdin=subprocess.DEVNULL)
                ended = f"exit {done.returncode}"
            except subprocess.TimeoutExpired:
                ended = "timeout"
            seconds = time.monotonic() - started
        calls = read_ledger((folder / "ledger.jsonl").read_text(encoding="utf-8").splitlines())
        records = [json.loads(line) for line in (folder / "observe.jsonl").read_text(encoding="utf-8").splitlines()]
        made = (ws / "hello.py").exists()
    finally:
        for path in (home, ws, folder):
            shutil.rmtree(path, ignore_errors=True)
    by = {t: [r for r in records if r["table"] == t] for t in ("pl_usage", "pl_spans", "act_tool_calls")}
    return {
        "harness": harness_name, "harness_version": harness.version, "model": model, "host": host, "ended": ended,
        "seconds": round(seconds, 1), "made_hello": made,
        "ledger": {"calls": len(calls), "answered": sum(c.status < 400 for c in calls),
                   "input_tokens": sum(c.input_tokens for c in calls), "output_tokens": sum(c.output_tokens for c in calls),
                   "cache_read_tokens": sum(c.cache_read_tokens for c in calls),
                   "cache_write_tokens": sum(c.cache_write_tokens for c in calls),
                   "cost_usd": round(sum(c.cost_usd or 0 for c in calls), 9),
                   "tool_calls": [t for c in calls for t in c.tool_calls], "empty": sum(c.empty_answer for c in calls)},
        "records": {table: len(rows) for table, rows in by.items()},
        "usage_rows_by_type": dict(Counter(r["token_type"] for r in by["pl_usage"])),
        "usage_tokens": {t: sum(r["tokens"] for r in by["pl_usage"] if r["token_type"] == t)
                         for t in ("input", "output", "cache_write", "cache_read")},
        "span_cost_usd": round(sum(r["attrs"]["cost_usd"] or 0 for r in by["pl_spans"]), 9),
        "record_tools": [r["tool"] for r in by["act_tool_calls"]],
        "sids": sorted({r["sid"] for r in records}),
        "plans": sorted({r.get("plan_id") or r.get("attrs", {}).get("plan") or "" for r in records if r["table"] != "pl_usage"}),
        "services": sorted({r["service"] for r in by["act_tool_calls"]}),
        "samples": {table: rows[0] for table, rows in by.items() if rows},
    }


def summary(harness_name: str, calls: list, records: list[dict]) -> dict:
    """What the records of one run say, next to what its calls in the ledger say."""
    by = {t: [r for r in records if r["table"] == t] for t in ("pl_usage", "pl_spans", "act_tool_calls")}
    return {
        "ledger": {"calls": len(calls), "input_tokens": sum(c.input_tokens for c in calls),
                   "output_tokens": sum(c.output_tokens for c in calls), "cache_read_tokens": sum(c.cache_read_tokens for c in calls),
                   "cache_write_tokens": sum(c.cache_write_tokens for c in calls),
                   "cost_usd": round(sum(c.cost_usd or 0 for c in calls), 9), "tool_calls": [t for c in calls for t in c.tool_calls]},
        "records": {table: len(rows) for table, rows in by.items()},
        "usage_tokens": {t: sum(r["tokens"] for r in by["pl_usage"] if r["token_type"] == t)
                         for t in ("input", "output", "cache_write", "cache_read")},
        "span_cost_usd": round(sum(r["attrs"]["cost_usd"] or 0 for r in by["pl_spans"]), 9),
        "record_tools": [r["tool"] for r in by["act_tool_calls"]],
        "sids": sorted({r["sid"] for r in records}), "services": sorted({r["service"] for r in by["act_tool_calls"]}),
        "plans": sorted({r.get("plan_id") or r.get("attrs", {}).get("plan") or "" for r in records if r["table"] != "pl_usage"}),
    }


def shared() -> dict:
    """One gateway for a Codex run and a dsh run, one after the other, each naming itself on every call by header; the
    records of each sid set against that run's calls in the shared ledger."""
    from aisdk.config_loader import gateway_config_from_dict
    from aisdk.core.gateway import read_ledger
    from aisdk.gateway import Gateway

    folder = Path(tempfile.mkdtemp(prefix="observe-shared-"))
    routes = [{"match": m, "hosts": [h], **({"body": {"reasoning": {"effort": e}}} if e else {})} for m, h, e in RUNS.values()]
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "ledger": str(folder / "ledger.jsonl"), "routes": routes,
                                       "observe": 1, "observe_output": {"sink": str(folder / "observe.jsonl"), "preset": "aisdlc",
                                                                        "tags_from_headers": HEADERS}})
    out, calls_of = [], {}
    try:
        with Gateway(config, environ={}) as gateway:
            for name, (model, _, effort) in RUNS.items():
                harness = hs.HARNESSES[name]
                home, ws = (Path(tempfile.mkdtemp(prefix=f"{name}-{p}-", dir=hr.HOMES)) for p in ("home", "ws"))
                named = {"X-AISDLC-SID": f"shared-{name}", "X-AISDLC-Plan": "256", "X-AISDLC-Service": name}
                env = hr.harness_env(harness, ws, home, gateway.base_url, model, effort)
                env.update(harness.prepare(home, gateway.base_url, model, effort, headers=named))
                before = len(gateway.ledger.calls)
                try:
                    done = subprocess.run(harness.command(TASK, model, ws), cwd=ws, env=env, capture_output=True, text=True,
                                          timeout=600, stdin=subprocess.DEVNULL)
                    ended = f"exit {done.returncode}"
                except subprocess.TimeoutExpired:
                    ended = "timeout"
                calls_of[name] = gateway.ledger.calls[before:]
                out.append({"harness": name, "ended": ended, "made_hello": (ws / "hello.py").exists()})
                for path in (home, ws):
                    shutil.rmtree(path, ignore_errors=True)
        calls = read_ledger((folder / "ledger.jsonl").read_text(encoding="utf-8").splitlines())
        records = [json.loads(line) for line in (folder / "observe.jsonl").read_text(encoding="utf-8").splitlines()]
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    for run in out:
        mine = [r for r in records if r["sid"] == f"shared-{run['harness']}"]
        run.update(summary(run["harness"], calls_of[run["harness"]], mine))
    return {"gateways": 1, "ledger_calls": len(calls), "records": len(records), "tags_from_headers": HEADERS,
            "sids_seen": sorted({r["sid"] for r in records}), "runs": out}


def main() -> int:
    if "--shared" in sys.argv[1:]:
        path = OUT / "results.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["shared"] = shared()
        path.write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")
        for r in data["shared"]["runs"]:
            print(f"shared {r['harness']}: {r['ended']} hello={r['made_hello']} calls={r['ledger']['calls']} records={r['records']} "
                  f"sids={r['sids']} tools={r['record_tools']}", flush=True)
        return 0
    runs = [observed(name) for name in RUNS]
    OUT.mkdir(parents=True, exist_ok=True)
    data = {"check": "the gateway's observation records (aisdlc preset) against its ledger, one task per harness", "task": TASK,
            "runs": runs}
    (OUT / "results.json").write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")
    for r in runs:
        print(f"{r['harness']}: {r['ended']} hello={r['made_hello']} calls={r['ledger']['calls']} records={r['records']} "
              f"tools={r['record_tools']} ${r['ledger']['cost_usd']:.5f}", flush=True)
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    sys.path.insert(0, str(cr.REPO / "src"))
    sys.exit(main())
