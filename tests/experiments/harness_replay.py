"""One commit, one harness, one model: the same task as the replay experiments, run through its own AIsdk gateway, graded by
the tests that already exist, and measured from the gateway's ledger, so every harness is measured the same way.

    python3 tests/experiments/harness_replay.py --harness codex --model openai/gpt-6-luna --host openai/flex --effort low --commit e9c3961

What a run records: whether it solved the commit (its tests pass, no regression), how it ended, the seconds it took, and from
the ledger the model calls, the prefill (every call's whole prompt added up), the cached, written and fresh parts of it, the
output tokens, the cost, the hosts that answered and the calls refused.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Iterable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc_replay as cr  # noqa: E402
import harnesses as hs  # noqa: E402

HOMES = Path.home() / ".cache" / "aisdk-harnesses"  # a harness's own home for one run; Codex refuses helpers under /tmp


def ledger_numbers(calls: Iterable) -> dict:
    """What the gateway's ledger says about a run. ``calls`` are the model calls that got an answer; refused and failed calls
    are counted apart, with their reasons."""
    calls = list(calls)
    ok = [c for c in calls if c.status < 400 and c.refused is None]
    prefill = sum(c.input_tokens for c in ok)
    cached = sum(c.cache_read_tokens for c in ok)
    written = sum(c.cache_write_tokens for c in ok)
    return {
        "calls": len(ok), "prefill_tokens": prefill, "cache_read_tokens": cached, "cache_write_tokens": written,
        "fresh_tokens": max(0, prefill - cached - written), "output_tokens": sum(c.output_tokens for c in ok),
        "cost_usd": round(sum(c.cost_usd or 0.0 for c in ok), 9), "unpriced": sum(c.cost_usd is None for c in ok),
        "hit_rate": round(cached / prefill, 4) if prefill else None, "hosts": dict(Counter(c.host or "?" for c in ok)),
        "host_changes": sum(c.host_changed for c in ok), "agents": len({c.system_hash for c in ok if c.system_hash}),
        "failed_calls": [cr.scrub(f"{c.status}: {c.error or '?'}")[:300] for c in calls if c.status >= 400 or c.refused],
        "unfinished": sum(c.unfinished for c in ok), "stream_ends": dict(Counter(c.stream_end or "-" for c in ok)),
        "empty": sum(c.empty_answer for c in ok),
    }


CALL_FIELDS = ("status", "stream", "stream_end", "last_event", "host", "input_tokens", "cache_read_tokens", "cache_write_tokens",
               "output_tokens", "cost_usd", "ttfb_s", "seconds")


def call_entries(calls: Iterable) -> list[dict]:
    """The ledger's calls, one small dict each: when each started (seconds after the first), how it ended and what it said it
    cost. Only numbers and event names: no prompt, no answer, no header."""
    calls = list(calls)
    first = min((c.ts for c in calls), default=0.0)
    return [{"at_s": round(c.ts - first, 3), **{k: getattr(c, k) for k in CALL_FIELDS}} for c in calls]


def harness_env(harness: hs.Harness, ws: Path, home: Path, base_url: str, model: str, effort: Optional[str]) -> dict[str, str]:
    """The child's environment: this process's, without secrets, reaching the local gateway directly, plus the harness's own."""
    env = cr.child_env(os.environ)
    for name in ("NO_PROXY", "no_proxy"):
        env[name] = ",".join(x for x in (env.get(name, ""), "127.0.0.1", "localhost") if x)
    env.update(PYTHONPATH=str(ws / "src"), PYTHONDONTWRITEBYTECODE="1")
    env.update(harness.prepare(home, base_url, model, effort))
    return env


def share_groups(gateway, holder) -> None:
    """Let ``gateway`` place its sessions in the cache groups of ``holder`` (one gateway per run keeps one ledger per run;
    the runs of a batch still share their groups and their warm-up)."""
    gateway.groups, gateway._warm, gateway._groups_lock = holder.groups, holder._warm, holder._groups_lock


def run(commit: str, harness_name: str, model: str, host: str, effort: Optional[str] = None, timeout: int = cr.TIMEOUT_S,
        keep_calls: bool = False, cache: Optional[dict] = None, groups_of=None) -> dict:
    """Run ``harness_name`` with ``model`` pinned to ``host`` on ``commit``; the result as a plain dict. With ``keep_calls``,
    it also holds every ledger call (``call_entries``) under ``ledger``, and the first call's time under ``started_at``.
    ``cache`` sets the gateway's cache options; ``groups_of`` is a gateway whose cache groups this run's gateway shares."""
    from aisdk.core.gateway import read_ledger

    harness = hs.HARNESSES[harness_name]
    total = cr.oracle(commit)
    ws = cr.workspace(commit)
    HOMES.mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix=f"{harness_name}-", dir=HOMES))
    ledger_dir = Path(tempfile.mkdtemp(prefix="hr-ledger-"))
    try:
        before = cr.run_tests(ws)
        task = cr.task_prompt(commit)
        gateway = cr.gateway_for(model, host, effort, ledger_dir / "ledger.jsonl", cache)
        if groups_of is not None:
            share_groups(gateway, groups_of)
        gateway.start()
        try:
            env = harness_env(harness, ws, home, gateway.base_url, model, effort)
            started = time.monotonic()
            try:
                done = subprocess.run(harness.command(task, model, ws), cwd=ws, env=env, capture_output=True, text=True,
                                      timeout=timeout, stdin=subprocess.DEVNULL)  # Codex otherwise waits to read more input
                ended, out, err = f"exit {done.returncode}", done.stdout, done.stderr
            except subprocess.TimeoutExpired as late:
                ended = "timeout"
                out = late.stdout.decode("utf-8", "replace") if isinstance(late.stdout, bytes) else (late.stdout or "")
                err = late.stderr.decode("utf-8", "replace") if isinstance(late.stderr, bytes) else (late.stderr or "")
            seconds = time.monotonic() - started
        finally:
            gateway.close()
        path = ledger_dir / "ledger.jsonl"
        calls = read_ledger(path.read_text(encoding="utf-8").splitlines()) if path.exists() else []
        graded = cr.grade(ws, commit_tests=cr.test_files(commit), expected_src=cr.source_files(commit), expected_total=total,
                          before=before)
        return {"commit": commit, "subject": cr.subject(commit), "harness": harness_name, "wire": harness.wire,
                "harness_version": harness.version, "model": model, "host": host, "effort": effort, "ended": ended,
                "seconds": round(seconds, 1), "solved": graded.solved, "grade": asdict(graded), **ledger_numbers(calls),
                "stdout_tail": cr.scrub(out[-1500:]), "stderr_tail": cr.scrub(err[-1500:]),
                **({"ledger": call_entries(calls), "started_at": min((c.ts for c in calls), default=None),
                    "sessions": sorted({c.session for c in calls if c.session})} if keep_calls else {})}
    finally:
        for folder in (ws, home, ledger_dir):
            shutil.rmtree(folder, ignore_errors=True)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--harness", choices=sorted(hs.HARNESSES), required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--effort")
    parser.add_argument("--commit", required=True)
    args = parser.parse_args(argv)
    print(json.dumps(run(args.commit, args.harness, args.model, args.host, args.effort), indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(cr.REPO / "src"))
    sys.exit(main())
