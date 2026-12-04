"""Does asking the model to batch its tool calls save turns, money and time? DeepSeek pinned to one host, in Claude Code, on this
repository's own commits.

    python3 tests/experiments/batching.py      # 2 groups x 2 repetitions x 8 commits -> docs/experiments/batching/results.json

The two groups differ in one sentence of the task (``cc_replay.BATCH``): ``plain`` is the task as before; ``batch`` adds "when you
already know several edits or several files to read, make them in one reply". Each group runs twice, so the report can tell a
difference from the spread between two runs of the same group. The four sequences run at the same time, one thread each, every
run with its own workspace and its own gateway pinned to the same host.
"""
import json
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc_replay as cr  # noqa: E402

OUT = cr.REPO / "docs" / "experiments" / "batching"
HOST = cr.PIN_HOST
SEQUENCES = (("plain", 1), ("plain", 2), ("batch", 1), ("batch", 2))
BUDGET_EACH = 0.2


def main() -> int:
    folders = {seq: Path(tempfile.mkdtemp(prefix="batching-")) for seq in SEQUENCES}

    def one(seq):
        group, rep = seq
        cr.run_variant(cr.MODEL, HOST, None, False, folders[seq], budget=BUDGET_EACH, batch=group == "batch")
        runs = json.loads((folders[seq] / "results.json").read_text())["runs"]
        return [{**run, "group": group, "rep": rep} for run in runs]

    with ThreadPoolExecutor(max_workers=len(SEQUENCES)) as pool:
        parts = list(pool.map(one, SEQUENCES))
    runs = [run for part in parts for run in part]
    data = {"experiment": "batching tool calls in Claude Code", "model": cr.MODEL, "host": HOST, "commits": list(cr.COMMITS),
            "groups": {"plain": "the task as before", "batch": cr.BATCH.strip()}, "repetitions": 2, "budget_each_usd": BUDGET_EACH,
            "max_turns": cr.MAX_TURNS, "total_cost_usd": round(sum(r["calls_cost_usd"] or 0 for r in runs), 9), "runs": runs}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")
    for folder in folders.values():
        shutil.rmtree(folder, ignore_errors=True)
    print(f"batching: {len(runs)} runs, ${data['total_cost_usd']:.4f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
