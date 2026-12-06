"""A budget for each run: calls that name one run in the run header share it; a run past it is refused (status 402, in its
API's own format) while other runs and calls that name no run go on; the ledger keeps each call's run, so a restarted gateway
still knows what each run spent; the header never goes upstream; without the setting nothing changes."""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aisdk.config_loader import gateway_config_from_dict
from aisdk.gateway import Gateway

COST = 0.3  # each call costs this, so a run's second call crosses a 0.5 budget and its third is refused


class Upstream:
    """A fake upstream that answers every call with a cost of ``COST`` and keeps the headers it got."""

    def __init__(self):
        self.headers: list[dict] = []
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                upstream.headers.append({k.lower(): v for k, v in self.headers.items()})
                usage = ({"input_tokens": 5, "output_tokens": 1, "cost": COST} if "/messages" in self.path else
                         {"prompt_tokens": 5, "completion_tokens": 1, "cost": COST})
                payload = json.dumps({"id": "x", "model": body.get("model"), "usage": usage}).encode()
                self.send_response(200)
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
def upstream():
    fake = Upstream()
    yield fake
    fake.close()


def gateway(upstream, tmp_path, **extra):
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": upstream.url, "ledger": str(tmp_path / "ledger.jsonl"),
                                       **extra})
    return Gateway(config, environ={})


def call(gw, run=None, wire="openai", header="X-Run-Id"):
    path, body = (("/v1/messages", {"model": "m/x", "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]})
                  if wire == "anthropic" else ("/v1/chat/completions", {"model": "m/x", "messages": [{"role": "user", "content": "hi"}]}))
    headers = {"Content-Type": "application/json", "Authorization": "Bearer t", **({header: run} if run else {})}
    request = urllib.request.Request(gw.base_url + path, data=json.dumps(body).encode(), method="POST", headers=headers)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as refused:
        return refused.code, json.loads(refused.read())


def test_a_run_past_its_budget_is_refused_while_other_runs_and_unnamed_calls_go_on(upstream, tmp_path):
    with gateway(upstream, tmp_path, max_usd_per_run=0.5) as gw:
        assert [call(gw, "run-a")[0] for _ in range(2)] == [200, 200], "the second call crosses the line and still runs"
        status, body = call(gw, "run-a")
        assert status == 402 and "for the run 'run-a' is spent" in body["error"]["message"]
        status, body = call(gw, "run-a", wire="anthropic")
        assert status == 402 and body["type"] == "error" and body["error"]["type"] == "budget_exceeded"
        assert call(gw, "run-b")[0] == 200 and call(gw)[0] == 200 and call(gw)[0] == 200, "others go on"
    lines = [json.loads(line) for line in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert [(line["run"], line["refused"]) for line in lines] == [
        ("run-a", None), ("run-a", None), ("run-a", "budget"), ("run-a", "budget"), ("run-b", None), (None, None), (None, None)]
    assert all("x-run-id" not in h for h in upstream.headers), "the run header never goes upstream"
    assert len(upstream.headers) == 5, "refused calls never reach the upstream"


def test_a_restarted_gateway_still_knows_what_each_run_spent(upstream, tmp_path):
    with gateway(upstream, tmp_path, max_usd_per_run=0.5) as gw:
        call(gw, "run-a")
        call(gw, "run-a")
    with gateway(upstream, tmp_path, max_usd_per_run=0.5) as again:
        assert again.ledger.run_spent == {"run-a": pytest.approx(0.6)}
        assert call(again, "run-a")[0] == 402 and call(again, "run-b")[0] == 200


def test_the_run_header_can_be_named_and_the_gateway_budget_still_holds(upstream, tmp_path):
    with gateway(upstream, tmp_path, max_usd_per_run=5.0, run_header="X-Job", max_usd=0.5) as gw:
        assert call(gw, "j1", header="X-Job")[0] == 200 and call(gw, "j2", header="X-Job")[0] == 200
        status, body = call(gw, "j3", header="X-Job")
        assert status == 402 and "raise max_usd in" in body["error"]["message"], "the gateway's own budget is spent first"
    assert all("x-job" not in h for h in upstream.headers)


def test_without_a_run_budget_the_header_goes_on_and_no_run_is_kept(upstream, tmp_path):
    with gateway(upstream, tmp_path) as gw:
        assert [call(gw, "run-a")[0] for _ in range(4)] == [200] * 4
    assert all(h.get("x-run-id") == "run-a" for h in upstream.headers)
    assert {json.loads(line)["run"] for line in (tmp_path / "ledger.jsonl").read_text().splitlines()} == {None}
