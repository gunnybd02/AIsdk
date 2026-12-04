"""Cache groups: sessions of one model share a cache key a few at a time, and with the warm-up the first call of each later
session of a group waits for the first call of the group's leader, so the part they share is cached before they ask for it."""
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aisdk.config_loader import gateway_config_from_dict
from aisdk.contract.gateway import GatewayCacheConfig
from aisdk.core import gateway as core
from aisdk.core.cache.capabilities import load_rules
from aisdk.core.cachegroups import CacheGroups
from aisdk.gateway import Gateway

# ---------------------------------------------------------------- placing sessions


def test_sessions_of_a_model_are_put_together_a_few_at_a_time_in_the_order_they_came():
    groups = CacheGroups(size=3)
    placed = [groups.place("openai/x", f"s{i}") for i in range(7)]
    keys = [p.key for p in placed]
    assert keys[0] == keys[1] == keys[2] != keys[3] == keys[4] == keys[5] != keys[6] and len(set(keys)) == 3
    assert [p.leader for p in placed] == [True, False, False, True, False, False, True]
    assert all(p.first for p in placed)
    again = groups.place("openai/x", "s1")
    assert (again.key, again.leader, again.first) == (keys[1], False, False), "a session keeps its group"
    other = groups.place("deepseek/y", "s0")
    assert other.leader and other.key not in keys, "each model has its own groups"
    assert keys[0].startswith("aisdk-") and "openai" not in keys[0], "the key names no model or session"
    assert CacheGroups(size=3).place("openai/x", "zz").key == keys[0], "the same on every gateway"


def test_the_group_key_goes_on_chat_and_responses_requests_and_replaces_the_harness_s_own():
    rules, cache = load_rules(), GatewayCacheConfig()
    body = {"model": "openai/x", "input": "hi", "prompt_cache_key": "codex-own"}
    assert core.rewrite(body, "responses", None, cache, rules, "s1", "aisdk-g")[0]["prompt_cache_key"] == "aisdk-g"
    chat = {"model": "openai/x", "messages": [{"role": "user", "content": "hi"}]}
    assert core.rewrite(chat, "openai", None, cache, rules, "s1", "aisdk-g")[0]["prompt_cache_key"] == "aisdk-g"
    anthropic = {"model": "anthropic/claude-x", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 5}
    assert "prompt_cache_key" not in core.rewrite(anthropic, "anthropic", None, cache, rules, "s1", "aisdk-g")[0]
    assert core.rewrite(body, "responses", None, cache, rules, "s1")[0]["prompt_cache_key"] == "codex-own", "unchanged without"
    assert GatewayCacheConfig().key_scope == "session" and not GatewayCacheConfig().warmup


# ---------------------------------------------------------------- through the server


class Upstream:
    """A fake upstream that answers each call after ``delay`` seconds and keeps when it got it and the cache key it carried."""

    def __init__(self, delay: float = 0.0, fail_first: bool = False):
        self.delay, self.fail_first, self.seen = delay, fail_first, []
        self.lock = threading.Lock()
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                with upstream.lock:
                    upstream.seen.append((time.monotonic(), body.get("prompt_cache_key"), body.get("input")))
                    failing = upstream.fail_first and len(upstream.seen) == 1
                time.sleep(upstream.delay)
                payload = json.dumps({"id": "r", "model": "openai/x", "usage": {"input_tokens": 5, "output_tokens": 1}}).encode()
                self.send_response(500 if failing else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/api"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def make(tmp_path):
    made = []

    def build(delay=0.0, fail_first=False, **cache):
        upstream = Upstream(delay, fail_first)
        config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": upstream.url,
                                           "ledger": str(tmp_path / "ledger.jsonl"), "cache": cache})
        gateway = Gateway(config, environ={}).start()
        made.append((upstream, gateway))
        return upstream, gateway

    yield build
    for upstream, gateway in made:
        gateway.close()
        upstream.close()


def post(gateway, session, text="hi"):
    body = {"model": "openai/x", "input": text, "prompt_cache_key": session}
    request = urllib.request.Request(gateway.base_url + "/v1/responses", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer t"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as answer:
            return answer.status
    except urllib.error.HTTPError as failed:
        return failed.code


def all_at_once(gateway, sessions):
    threads = [threading.Thread(target=post, args=(gateway, s, f"first of {s}")) for s in sessions]
    for t in threads:
        t.start()
        time.sleep(0.02)  # the order they come in: s0 first
    for t in threads:
        t.join()


def test_every_call_of_a_session_carries_its_group_s_key(make):
    upstream, gateway = make(key_scope="group", group_size=2)
    for session in ("s0", "s1", "s2", "s0", "s2"):
        post(gateway, session)
    keys = [key for _, key, _ in upstream.seen]
    assert keys[0] == keys[1] == keys[3] != keys[2] == keys[4] and keys[0].startswith("aisdk-")


def test_by_default_the_harness_s_own_key_goes_on_and_nothing_waits(make):
    upstream, gateway = make(delay=0.3)
    started = time.monotonic()
    all_at_once(gateway, ["s0", "s1", "s2"])
    assert [key for _, key, _ in sorted(upstream.seen)] == ["s0", "s1", "s2"]
    assert time.monotonic() - started < 0.8, "the three went at once"


def test_with_the_warm_up_later_sessions_wait_for_the_leader_s_first_call_only(make):
    upstream, gateway = make(delay=0.4, key_scope="group", group_size=3, warmup=True)
    all_at_once(gateway, ["s0", "s1", "s2", "s3"])
    got = {text: at for at, _, text in upstream.seen}
    leader_done = got["first of s0"] + 0.4
    assert got["first of s1"] >= leader_done - 0.05 and got["first of s2"] >= leader_done - 0.05, "they waited"
    assert got["first of s3"] < leader_done - 0.2, "s3 leads the next group: it did not wait"
    started = time.monotonic()
    all_at_once(gateway, ["s1", "s2"])
    assert time.monotonic() - started < 0.7, "a session's later calls are never held"


def test_a_leader_that_fails_still_lets_its_group_go_on_and_a_lost_one_holds_it_only_so_long(make):
    upstream, gateway = make(fail_first=True, key_scope="group", group_size=2, warmup=True)
    assert post(gateway, "s0") == 500
    started = time.monotonic()
    assert post(gateway, "s1") == 200 and time.monotonic() - started < 0.5, "the failed leader's call released its group"
    upstream2, slow = make(delay=1.5, key_scope="group", group_size=2, warmup=True)
    slow.warmup_wait_s = 0.3
    all_at_once(slow, ["a0", "a1"])
    got = {text: at for at, _, text in upstream2.seen}
    assert got["first of a1"] - got["first of a0"] < 1.0, "the wait ends after warmup_wait_s, not when the leader is done"
