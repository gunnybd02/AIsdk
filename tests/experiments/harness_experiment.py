"""Each model through its maker's harness and through the Anthropic-wire CLI, on the same commits, all through the AIsdk gateway:
GPT-6 Luna (flex, effort low) through Codex and through the CLI, DeepSeek (pinned to DeepInfra) through the DeepSeek harness and
through the CLI. Eight feature commits and three refactoring commits, 44 runs, every number read from the gateway's ledger.

    python3 tests/experiments/harness_experiment.py   # -> docs/experiments/harnesses/results.json (written after every run)

The runs go at the same time, a few at once, in an order that interleaves the arms, so the hosts' load falls on every arm alike.
"""
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc_replay as cr  # noqa: E402
import harness_replay as hr  # noqa: E402
import harnesses as hs  # noqa: E402

OUT = cr.REPO / "docs" / "experiments" / "harnesses"
REFACTORS = ("937bd94", "789f9f0", "2ad2b92")
COMMITS = tuple(cr.COMMITS) + REFACTORS
ARMS = {  # arm -> (harness, model, pinned host, reasoning effort)
    "luna-codex": ("codex", "openai/gpt-6-luna", "openai/flex", "low"),
    "luna-cli": ("claude-code", "openai/gpt-6-luna", "openai/flex", "low"),
    "deepseek-dsh": ("dsh", cr.MODEL, cr.PIN_HOST, None),
    "deepseek-cli": ("claude-code", cr.MODEL, cr.PIN_HOST, None),
}
AT_ONCE = 8


def jobs() -> list[tuple[str, str]]:
    """(arm, commit) for every arm on every commit, the arms taking turns on each commit."""
    return [(arm, commit) for commit in COMMITS for arm in ARMS]


def main() -> int:
    runs: list[dict] = []
    lock = threading.Lock()

    def save() -> None:
        data = {"experiment": "models through their maker's harness and through the Anthropic-wire CLI, via the AIsdk gateway",
                "commits": list(COMMITS), "refactors": list(REFACTORS), "arms": {k: list(v) for k, v in ARMS.items()},
                "versions": {name: h.version for name, h in hs.HARNESSES.items()}, "timeout_s": cr.TIMEOUT_S,
                "total_cost_usd": round(sum(r["cost_usd"] for r in runs), 9), "runs": sorted(runs, key=lambda r: (r["arm"], r["commit"]))}
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "results.json").write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")

    def one(job: tuple[str, str]) -> None:
        arm, commit = job
        harness, model, host, effort = ARMS[arm]
        try:
            result = hr.run(commit, harness, model, host, effort)
        except Exception as e:  # one broken run must not stop the others; it is recorded as such
            result = {"commit": commit, "harness": harness, "model": model, "host": host, "effort": effort, "ended": "error",
                      "error": cr.scrub(f"{type(e).__name__}: {e}")[:500], "solved": False, "calls": 0, "cost_usd": 0.0}
        result["arm"] = arm
        with lock:
            runs.append(result)
            save()
        print(f"{arm} {commit}: solved={result['solved']} calls={result['calls']} {result.get('seconds')}s "
              f"${result['cost_usd']:.5f} ended={result['ended']}", flush=True)

    with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
        list(pool.map(one, jobs()))
    print(f"harnesses: {len(runs)} runs, ${sum(r['cost_usd'] for r in runs):.4f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(cr.REPO / "src"))
    sys.exit(main())
