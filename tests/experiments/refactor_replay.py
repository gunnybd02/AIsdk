"""Refactoring commits given to GPT-6 Luna on flex and to DeepSeek, at three levels of guidance, in Claude Code through the AIsdk
gateway: how far each model gets, and how much hand-holding it needs.

    python3 tests/experiments/refactor_replay.py   # 2 models x 3 levels x 3 commits -> docs/experiments/refactor/results.json

The commits are this repository's own refactors, whose tests are architecture rules rather than behaviour: no import cycle and
the skills loader moved to adapters (937bd94), no two functions with the same body (789f9f0), ruff and mypy clean (2ad2b92).

The levels of guidance:
  ``task``  the tests and the commit's title, as in the earlier experiments;
  ``files`` the same, plus the source files the original change edited;
  ``how``   the same, plus the original commit's message body: how it was done (close to the answer).

Six sequences run at the same time, one thread each (a model at a level, over the three commits); every run has its own
workspace and its own gateway pinned to the model's host.
"""
import json
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc_replay as cr  # noqa: E402

OUT = cr.REPO / "docs" / "experiments" / "refactor"
COMMITS = ("937bd94", "789f9f0", "2ad2b92")
MODELS = {  # name -> (model id, pinned host, reasoning effort)
    "luna": ("openai/gpt-6-luna", "openai/flex", "low"),
    "deepseek": (cr.MODEL, cr.PIN_HOST, None),
}
LEVELS = {"task": (False, False), "files": (True, False), "how": (True, True)}  # level -> (hints, how)
SEQUENCES = tuple((name, level) for name in MODELS for level in LEVELS)
BUDGET_EACH = 0.2


def main() -> int:
    folders = {seq: Path(tempfile.mkdtemp(prefix="refactor-")) for seq in SEQUENCES}

    def one(seq):
        name, level = seq
        model, host, effort = MODELS[name]
        hints, how = LEVELS[level]
        cr.run_variant(model, host, effort, hints, folders[seq], only=list(COMMITS), budget=BUDGET_EACH, how=how)
        runs = json.loads((folders[seq] / "results.json").read_text())["runs"]
        return [{**run, "agent": name, "level": level, "host": host} for run in runs]

    with ThreadPoolExecutor(max_workers=len(SEQUENCES)) as pool:
        parts = list(pool.map(one, SEQUENCES))
    runs = [run for part in parts for run in part]
    data = {"experiment": "refactoring commits at three levels of guidance", "commits": list(COMMITS),
            "models": {name: {"model": m, "host": h, "effort": e} for name, (m, h, e) in MODELS.items()},
            "levels": {"task": "the tests and the commit's title", "files": "plus the source files the change edited",
                       "how": "plus the original commit's message body"},
            "budget_each_usd": BUDGET_EACH, "max_turns": cr.MAX_TURNS, "timeout_s": cr.TIMEOUT_S,
            "total_cost_usd": round(sum(r["calls_cost_usd"] or 0 for r in runs), 9), "runs": runs}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")
    for folder in folders.values():
        shutil.rmtree(folder, ignore_errors=True)
    print(f"refactor: {len(runs)} runs, ${data['total_cost_usd']:.4f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(cr.REPO / "src"))
    sys.exit(main())
