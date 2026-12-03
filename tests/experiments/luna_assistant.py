"""GPT-6 Luna on OpenAI's flex tier, measured on this repository's own commits, in Claude Code through the AIsdk gateway.

    python3 tests/experiments/luna_assistant.py --luna        # 3 variants x 8 commits -> docs/experiments/luna/results.json
    python3 tests/experiments/luna_assistant.py --assistant   # Claude alone vs Claude + a Luna subagent -> assistant.json

The variants: reasoning effort ``low``, effort ``high``, and effort ``low`` with the task naming the files to change (more
hand-holding). They run at the same time, one thread each; every run has its own workspace and its own gateway.

The assistant runs: Claude Haiku is the main agent of Claude Code. Alone, it does the task. As a lead, it gives the
implementation to an ``implementer`` subagent whose file names Luna by its full model id, then checks the tests itself. (The
alias ``haiku`` does not work here: with a Haiku main model, Claude Code ran the subagent on that same Claude model, whatever
ANTHROPIC_DEFAULT_HAIKU_MODEL said.) The gateway's ledger splits the cost by model and by agent.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc_replay as cr  # noqa: E402

OUT = cr.REPO / "docs" / "experiments" / "luna"
LUNA = "openai/gpt-6-luna"
LUNA_HOST = "openai/flex"
CLAUDE = "anthropic/claude-haiku-5.5"
VARIANTS = (("low", False), ("high", False), ("low", True))
ASSISTANT_COMMITS = ("5a72aeb", "45424ec")
IMPLEMENTER = """---
name: implementer
description: Implements a code change so that the given tests pass. Give it the task, the test files and what you know.
tools: Read, Edit, Write, Glob, Grep, Bash
model: openai/gpt-6-luna
---
You implement code changes in this repository. Read the tests named in the task, change the code under src/ until they pass,
run `python3 -m pytest -q -p no:cacheprovider` to check, and report in at most three lines what you changed. Never edit tests.
"""
LEAD = ("\n\nYou lead: give the implementation to the implementer subagent (one call, with the task and the test files), then run "
        "the tests yourself. Fix only what it left broken.")


def run_luna(budget_each: float = 0.6) -> dict:
    """The three variants at once; their runs gathered in one file."""
    folders = {v: Path(tempfile.mkdtemp(prefix="luna-")) for v in VARIANTS}

    def one(variant):
        effort, hints = variant
        cr.run_variant(LUNA, LUNA_HOST, effort, hints, folders[variant], budget=budget_each)
        return json.loads((folders[variant] / "results.json").read_text())

    with ThreadPoolExecutor(max_workers=len(VARIANTS)) as pool:
        parts = list(pool.map(one, VARIANTS))
    runs = [run for part in parts for run in part["runs"]]
    data = {"experiment": "GPT-6 Luna on flex in Claude Code", "model": LUNA, "host": LUNA_HOST,
            "variants": [{"effort": e, "hints": h} for e, h in VARIANTS], "commits": list(cr.COMMITS),
            "total_cost_usd": round(sum(r["calls_cost_usd"] or 0 for r in runs), 9), "runs": runs}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")
    for folder in folders.values():
        shutil.rmtree(folder, ignore_errors=True)
    return data


def assistant_command(prompt: str, lead: bool) -> list[str]:
    command = cr.claude_command(prompt, cr.MAX_TURNS, model=CLAUDE)
    if lead:  # the Task tool starts subagents: allowed here, and no longer refused
        allowed = command.index("--allowedTools") + 1
        command[allowed] += ",Task,Agent"
        denied = command.index("--disallowedTools") + 1
        command[denied] = ",".join(t for t in command[denied].split(",") if t != "Task")
    return command


def assistant_run(commit: str, lead: bool) -> dict:
    """One run of Claude Haiku on a commit, alone or leading a Luna implementer; graded by the tests, priced by the ledger."""
    from aisdk.config_loader import gateway_config_from_dict
    from aisdk.core.gateway import read_ledger, summarize, summarize_agents
    from aisdk.gateway import Gateway

    total = cr.oracle(commit)
    ws = cr.workspace(commit)
    cfg, ledger_dir = Path(tempfile.mkdtemp(prefix="asst-cfg-")), Path(tempfile.mkdtemp(prefix="asst-ledger-"))
    try:
        if lead:
            (ws / ".claude" / "agents").mkdir(parents=True)
            (ws / ".claude" / "agents" / "implementer.md").write_text(IMPLEMENTER, encoding="utf-8")
        before = cr.run_tests(ws)
        prompt = cr.task_prompt(commit) + (LEAD if lead else "")
        routes = [{"match": "gpt-6-luna", "hosts": [LUNA_HOST], "body": {"reasoning": {"effort": "low"}}}]
        config = gateway_config_from_dict({"listen": "127.0.0.1:0", "ledger": str(ledger_dir / "ledger.jsonl"), "routes": routes})
        started = time.monotonic()
        with Gateway(config, environ={}) as gateway:
            env = cr.claude_env(ws, cfg, base_url=gateway.base_url, model=LUNA)  # the haiku alias and helper calls: Luna
            try:
                done = subprocess.run(assistant_command(prompt, lead), cwd=ws, env=env, capture_output=True, text=True,
                                      timeout=cr.TIMEOUT_S)
                ended = f"exit {done.returncode}"
            except subprocess.TimeoutExpired:
                ended = "timeout"
        seconds = time.monotonic() - started
        if lead:
            shutil.rmtree(ws / ".claude", ignore_errors=True)
        graded = cr.grade(ws, commit_tests=cr.test_files(commit), expected_src=cr.source_files(commit), expected_total=total,
                          before=before)
        path = ledger_dir / "ledger.jsonl"
        calls = read_ledger(path.read_text().splitlines()) if path.exists() else []
        by_model = {r.model: {"calls": r.calls, "cost": round(r.cost_usd, 9), "input": r.input_tokens, "cached": r.cache_read_tokens}
                    for r in summarize(calls)}
        agents = [{"agent": a.agent, "calls": a.calls, "cost": round(a.cost_usd, 9), "hit_rate": None if a.hit_rate is None else
                   round(a.hit_rate, 4), "models": sorted(a.models)} for a in summarize_agents(calls)]
        luna_cost = sum(v["cost"] for m, v in by_model.items() if "luna" in m)
        return {"commit": commit, "mode": "lead+luna" if lead else "alone", "ended": ended, "seconds": round(seconds, 1),
                "solved": graded.solved, "grade": asdict(graded), "calls": len(calls),
                "cost_usd": round(sum(c.cost_usd or 0 for c in calls), 9), "luna_cost_usd": round(luna_cost, 9),
                "claude_cost_usd": round(sum(v["cost"] for m, v in by_model.items() if "claude" in m), 9),
                "by_model": by_model, "agents": agents,
                "errors": [f"{c.status}: {c.error or '?'}" for c in calls if c.status >= 400]}
    finally:
        shutil.rmtree(ws, ignore_errors=True)
        shutil.rmtree(cfg, ignore_errors=True)
        shutil.rmtree(ledger_dir, ignore_errors=True)


def run_assistant() -> dict:
    runs = []
    for commit in ASSISTANT_COMMITS:
        for lead in (False, True):
            run = assistant_run(commit, lead)
            runs.append(run)
            print(f"{commit} {run['mode']}: solved={run['solved']} {run['seconds']}s ${run['cost_usd']:.5f} "
                  f"(claude ${run['claude_cost_usd']:.5f}, luna ${run['luna_cost_usd']:.5f}) calls={run['calls']} "
                  f"errors={len(run['errors'])} ended={run['ended']}", flush=True)
    data = {"experiment": "Luna as Claude's assistant in Claude Code", "lead": CLAUDE, "assistant": LUNA, "host": LUNA_HOST,
            "commits": list(ASSISTANT_COMMITS), "total_cost_usd": round(sum(r["cost_usd"] for r in runs), 9), "runs": runs}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "assistant.json").write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")
    return data


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--luna", action="store_true")
    parser.add_argument("--assistant", action="store_true")
    args = parser.parse_args(argv)
    if args.luna:
        data = run_luna()
        print(f"luna: {len(data['runs'])} runs, ${data['total_cost_usd']:.4f}", flush=True)
    if args.assistant:
        data = run_assistant()
        print(f"assistant: {len(data['runs'])} runs, ${data['total_cost_usd']:.4f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
