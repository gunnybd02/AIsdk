"""The saved results of the fan-out experiment hold together: six batches of eight Codex sessions (three cache-key ways, two
rounds), each way's keys as the gateway gave them, real costs that match the key, and the pattern the report rests on: a
session's first call reads from the cache only when a refused attempt of that same call came before it."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import cache_fanout as cf  # noqa: E402
import harnesses as hs  # noqa: E402

RAW = (cf.OUT / "results.json").read_text(encoding="utf-8")
DATA = json.loads(RAW)
BATCHES = DATA["batches"]
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")


def first_real(run: dict) -> tuple[int, dict]:
    """The index of a run's first answered call that had a prompt (empty refusals come before it), and that call."""
    return next((i, c) for i, c in enumerate(run["ledger"]) if c["status"] < 400 and c["input_tokens"])


def test_six_batches_three_ways_two_rounds_eight_sessions_each_and_no_secret():
    assert [(b["way"], b["round"]) for b in BATCHES] == cf.ORDER and len(cf.ORDER) == 6
    assert all([r["commit"] for r in b["runs"]] == list(cf.COMMITS) == DATA["commits"] for b in BATCHES)
    assert DATA["ways"] == cf.WAYS and DATA["stream_retries"] == hs.STREAM_RETRIES == 20
    assert not KEY.search(RAW) and "stdout_tail" not in RAW


def test_each_way_got_the_keys_it_asks_for():
    for b in BATCHES:
        keys = [r["cache_keys"] for r in b["runs"]]
        if b["way"] == "a":
            assert all(k == [] for k in keys), "the harness's own keys: the gateway put none of its own"
        else:
            assert all(len(k) == 1 for k in keys)
            sizes = sorted(sum(k == [key] for k in keys) for key in {k[0] for k in keys})
            assert sizes == ([2, 3, 3] if b["way"] == "b" else [8]), (b["way"], sizes)


def test_the_ledger_matches_the_key_in_every_batch():
    for b in BATCHES:
        assert abs(b["key_charged_usd"] - b["ledger_cost_usd"]) < 1e-6, (b["way"], b["round"])


def test_a_first_call_reads_the_cache_only_after_a_refused_attempt_of_itself():
    hits = misses = 0
    for b in BATCHES:
        for r in b["runs"]:
            index, call = first_real(r)
            refused_before = all(c["input_tokens"] == 0 and c["cost_usd"] is None for c in r["ledger"][:index])
            assert refused_before
            if index:
                hits += 1
                assert call["cache_read_tokens"] > 0.99 * call["input_tokens"] - 10, "the whole prompt, from its refused try"
            else:
                misses += 1
                assert call["cache_read_tokens"] == 0, (b["way"], b["round"], r["commit"])
    assert (hits, misses) == (7, 41)


def test_with_twenty_retries_no_run_was_lost_to_the_refusals():
    runs = [r for b in BATCHES for r in b["runs"]]
    assert sum(r["empty"] for r in runs) == 21 and sum(not r["solved"] for r in runs) == 1
    (lost,) = [r for r in runs if not r["solved"]]
    assert lost["ended"] == "exit 0" and lost["grade"]["commit_tests_passed"] == 7, "the model's own miss, not a refusal"


def test_the_probes_say_what_the_report_quotes():
    plain = DATA["probes"]["plain_shared_prompt"]
    assert [p["cached_tokens"] for p in plain] == [0, 4003, 0, 4003] and all(p["attempts"] == 1 for p in plain)
    codex = DATA["probes"]["codex_first_requests"]
    assert [(p["cached_tokens"], p["attempts"]) for p in codex] == [(0, 1), (10164, 3), (0, 1)]
