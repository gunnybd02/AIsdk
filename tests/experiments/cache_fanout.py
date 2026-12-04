"""Eight Codex sessions at once on GPT-6 Luna (flex): does the cache key decide what their first calls pay, and do more
retries keep a refused run going? Three ways, two rounds each, one batch at a time, every batch of eight together:

    a  each session's own cache key (as Codex sends it; the gateway's default)
    b  a key per group of three sessions, with the warm-up (later sessions wait for their group leader's first call)
    c  one key for all eight, no warm-up

    python3 tests/experiments/cache_fanout.py   # -> docs/experiments/cache-fanout/results.json (written after every batch)

Every Codex here retries a refused stream 20 times (its default is 5). Each run has its own gateway and ledger; the gateways of
a batch share their cache groups. The key's usage is read around each batch: nothing else may use the key meanwhile.
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc_replay as cr  # noqa: E402
import harness_replay as hr  # noqa: E402
import harnesses as hs  # noqa: E402

OUT = cr.REPO / "docs" / "experiments" / "cache-fanout"
MODEL, HOST, EFFORT = "openai/gpt-6-luna", "openai/flex", "low"
COMMITS = tuple(cr.COMMITS)  # the eight feature commits
WAYS = {
    "a": {},
    "b": {"key_scope": "group", "group_size": 3, "warmup": True},
    "c": {"key_scope": "group", "group_size": 8, "warmup": False},
}
ROUNDS = 2
ORDER = [(way, n) for n in range(1, ROUNDS + 1) for way in WAYS]  # a1 b1 c1 a2 b2 c2: the ways take turns


def first_call(run: dict) -> dict:
    """The first answered call of a run: its prompt and the part read from the cache."""
    calls = [c for c in run.get("ledger", []) if c["status"] < 400 and c["input_tokens"]]
    first = calls[0] if calls else {"input_tokens": 0, "cache_read_tokens": 0}
    return {"first_input_tokens": first["input_tokens"], "first_cached_tokens": first["cache_read_tokens"]}


def group_keys(holder) -> dict[str, str]:
    """The cache key each session got from the batch's groups, by the session's hash as the ledger has it."""
    from aisdk.core.gateway import session_key

    return {session_key(session): key for (_, session), (key, _) in holder.groups._placed.items()}


def batch(way: str, number: int) -> dict:
    cache = WAYS[way]
    holder = cr.gateway_for(MODEL, HOST, EFFORT, OUT / "unused.jsonl", cache)  # never started: it only holds the groups
    before = cr.settled_usage()
    started = time.time()

    def one(commit: str) -> dict:
        try:
            return hr.run(commit, "codex", MODEL, HOST, EFFORT, keep_calls=True, cache=cache or None, groups_of=holder)
        except Exception as e:  # recorded; the key is still read around the batch
            return {"commit": commit, "ended": "error", "error": cr.scrub(f"{type(e).__name__}: {e}")[:500], "solved": False,
                    "calls": 0, "cost_usd": 0.0, "ledger": [], "sessions": []}

    with ThreadPoolExecutor(max_workers=len(COMMITS)) as pool:
        runs = list(pool.map(one, COMMITS))
    after = cr.settled_usage()
    keys = group_keys(holder)
    for r in runs:
        r.pop("stdout_tail", None)
        r.update(first_call(r), way=way, round=number,
                 start_s=round(r["started_at"] - started, 1) if r.get("started_at") else None,
                 cache_keys=sorted({keys[s] for s in r.get("sessions", []) if s in keys}))
    return {"way": way, "round": number, "cache": cache, "key_charged_usd": round(after - before, 9),
            "ledger_cost_usd": round(sum(r["cost_usd"] for r in runs), 9), "runs": runs}


def main() -> int:
    batches: list[dict] = []
    for way, number in ORDER:
        batches.append(batch(way, number))
        data = {"experiment": "eight Codex sessions at once: the cache key and the warm-up, with 20 stream retries",
                "model": MODEL, "host": HOST, "effort": EFFORT, "commits": list(COMMITS), "ways": WAYS, "rounds": ROUNDS,
                "codex": hs.CODEX_VERSION, "stream_retries": hs.STREAM_RETRIES, "timeout_s": cr.TIMEOUT_S, "batches": batches}
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "results.json").write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")
        b = batches[-1]
        runs = b["runs"]
        print(f"{way}{number}: solved {sum(r['solved'] for r in runs)}/8, first cached "
              f"{sum(r['first_cached_tokens'] for r in runs)}/{sum(r['first_input_tokens'] for r in runs)}, "
              f"empty {sum(r.get('empty', 0) for r in runs)}, ledger ${b['ledger_cost_usd']:.5f} key ${b['key_charged_usd']:.5f}",
              flush=True)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(cr.REPO / "src"))
    sys.exit(main())
