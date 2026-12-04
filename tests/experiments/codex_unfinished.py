"""Codex's calls without a cost: are they streams cut short, and what did they really cost? Three runs of GPT-6 Luna through
Codex and one through the Anthropic-wire CLI as a control, one at a time, each through its own gateway that keeps every call
with how its stream ended. Around each run the key's usage is read once it settles, so the ledger's cost can be put next to
what the key was really charged.

    python3 tests/experiments/codex_unfinished.py              # -> docs/experiments/codex-unfinished/results.json
    python3 tests/experiments/codex_unfinished.py --together   # adds the load batch: eight Codex runs at once

The unpriced calls of the harness experiment came while eight runs went at once; the load batch does that again, with the key
read around the whole batch (runs at the same time cannot be told apart in the key's usage).

Nothing else may use the key while this runs: the key's usage is the whole account of its calls.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc_replay as cr  # noqa: E402
import harness_replay as hr  # noqa: E402
import harnesses as hs  # noqa: E402

OUT = cr.REPO / "docs" / "experiments" / "codex-unfinished"
MODEL, HOST, EFFORT = "openai/gpt-6-luna", "openai/flex", "low"
RUNS = (("codex", "789f9f0"), ("codex", "45424ec"), ("codex", "9ecc934"), ("claude-code", "789f9f0"))
TOGETHER = tuple(cr.COMMITS)  # the eight feature commits, all through Codex at once, as in the harness experiment


def compare(result: dict, key_before: float, key_after: float) -> dict:
    """The run's ledger set against the key: what the key was charged, what the ledger knows of, the gap, and the unpriced
    calls split by how their stream ended."""
    charged = round(key_after - key_before, 9)
    calls = result.get("ledger", [])
    unpriced = [c for c in calls if c["status"] < 400 and c["cost_usd"] is None]
    return {"key_charged_usd": charged, "ledger_cost_usd": result["cost_usd"],
            "gap_usd": round(charged - result["cost_usd"], 9),
            "unpriced_by_end": {end: sum((c["stream_end"] or "-") == end for c in unpriced)
                                for end in sorted({c["stream_end"] or "-" for c in unpriced})},
            "unpriced_last_events": sorted({c["last_event"] or "-" for c in unpriced})}


def one(harness: str, commit: str) -> dict:
    try:
        result = hr.run(commit, harness, MODEL, HOST, EFFORT, keep_calls=True)
    except Exception as e:  # recorded; the key is still read around it
        result = {"commit": commit, "harness": harness, "ended": "error", "error": cr.scrub(f"{type(e).__name__}: {e}")[:500],
                  "solved": False, "calls": 0, "cost_usd": 0.0, "ledger": []}
    result.pop("stdout_tail", None)
    return result


def together() -> int:
    """The load batch: Codex on the eight feature commits at once; its runs and the key's charge for the whole batch are added
    to the saved results."""
    path = OUT / "results.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    before = cr.settled_usage()
    with ThreadPoolExecutor(max_workers=len(TOGETHER)) as pool:
        runs = list(pool.map(lambda commit: one("codex", commit), TOGETHER))
    after = cr.settled_usage()
    batch = compare({"cost_usd": round(sum(r["cost_usd"] for r in runs), 9), "ledger": [c for r in runs for c in r["ledger"]]},
                    before, after)
    data["together"] = {"commits": list(TOGETHER), **batch, "runs": runs}
    path.write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")
    for r in runs:
        print(f"together {r['commit']}: solved={r['solved']} calls={r['calls']} unpriced={r.get('unpriced')} "
              f"unfinished={r.get('unfinished')} hosts={r.get('hosts')} ends={r.get('stream_ends')}", flush=True)
    print(f"together: ledger ${batch['ledger_cost_usd']:.5f} key ${batch['key_charged_usd']:.5f} "
          f"unpriced by end {batch['unpriced_by_end']}", flush=True)
    return 0


def main() -> int:
    if "--together" in sys.argv[1:]:
        return together()
    runs: list[dict] = []

    def save() -> None:
        data = {"experiment": "Codex calls without a cost: how their streams ended, and the ledger against the key's usage",
                "model": MODEL, "host": HOST, "effort": EFFORT, "runs_planned": [list(r) for r in RUNS],
                "versions": {name: h.version for name, h in hs.HARNESSES.items()}, "timeout_s": cr.TIMEOUT_S,
                "key_charged_usd": round(sum(r["key_charged_usd"] for r in runs), 9),
                "ledger_cost_usd": round(sum(r["ledger_cost_usd"] for r in runs), 9), "runs": runs}
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "results.json").write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")

    for harness, commit in RUNS:
        before = cr.settled_usage()
        result = one(harness, commit)
        after = cr.settled_usage()
        result.update(compare(result, before, after))
        runs.append(result)
        save()
        print(f"{harness} {commit}: solved={result['solved']} calls={result['calls']} unpriced={result.get('unpriced')} "
              f"unfinished={result.get('unfinished')} ledger ${result['ledger_cost_usd']:.5f} key ${result['key_charged_usd']:.5f} "
              f"ends={result.get('stream_ends')}", flush=True)
    print(f"codex-unfinished: {len(runs)} runs, key ${sum(r['key_charged_usd'] for r in runs):.5f}, "
          f"ledger ${sum(r['ledger_cost_usd'] for r in runs):.5f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(cr.REPO / "src"))
    sys.exit(main())
