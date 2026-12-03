"""A route's own body fields (a reasoning effort for a harness that has no setting for it), added only where the harness did not
set them; and the reason of a refused call kept in the ledger, without the request's content."""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aisdk.config_loader import gateway_config_from_dict
from aisdk.contract import GatewayCacheConfig, GatewayRoute
from aisdk.core import gateway as gw
from aisdk.core.cache.capabilities import load_rules
from aisdk.gateway import Gateway

LUNA = GatewayRoute(match="gpt-6-luna", hosts=("openai/flex",), body={"reasoning": {"effort": "low"}, "verbosity": "low"})


def test_the_route_body_is_added_where_the_harness_set_nothing():
    out, _ = gw.rewrite({"model": "openai/gpt-6-luna", "messages": []}, "openai", LUNA, GatewayCacheConfig(), load_rules())
    assert out["reasoning"] == {"effort": "low"} and out["verbosity"] == "low" and out["provider"]["only"] == ["openai/flex"]


def test_what_the_harness_set_wins_and_objects_are_merged_key_by_key():
    sent = {"model": "openai/gpt-6-luna", "messages": [], "reasoning": {"enabled": True, "effort": "high"}, "verbosity": "medium"}
    out, _ = gw.rewrite(sent, "anthropic", LUNA, GatewayCacheConfig(), load_rules())
    assert out["reasoning"] == {"enabled": True, "effort": "high"} and out["verbosity"] == "medium"
    partial = {"reasoning": {"enabled": True}}
    assert gw.add_missing(partial, {"reasoning": {"effort": "low"}, "x": 1}) == {"reasoning": {"enabled": True, "effort": "low"}, "x": 1}
    assert partial == {"reasoning": {"enabled": True}}, "the harness's body is not changed in place"
    assert gw.add_missing({"reasoning": "on"}, {"reasoning": {"effort": "low"}}) == {"reasoning": "on"}


def test_a_route_body_from_the_configuration_file():
    config = gateway_config_from_dict({"routes": [{"match": "gpt-6-luna", "hosts": ["openai/flex"],
                                                   "body": {"reasoning": {"effort": "low"}}}]})
    assert config.routes[0].body == {"reasoning": {"effort": "low"}}
    assert GatewayRoute(match="x", hosts=("h",)).body == {}


@pytest.fixture
def refusing():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen.append(json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0))))
            payload = json.dumps({"error": {"code": 400, "message": "Provider returned error",
                                            "metadata": {"raw": "Unsupported parameter: 'context_management'"}}}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/api", seen
    server.shutdown()
    server.server_close()


def test_a_refused_call_keeps_the_upstream_reason_and_the_field_names_but_not_the_content(tmp_path, refusing):
    url, seen = refusing
    config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": url, "ledger": str(tmp_path / "ledger.jsonl"),
                                       "routes": [{"match": "gpt-6-luna", "hosts": ["openai/flex"], "body": {"reasoning": {"effort": "low"}}}]})
    secret_prompt = "the customer's private order 4411"
    with Gateway(config, environ={}) as gateway:
        request = urllib.request.Request(gateway.base_url + "/v1/messages", method="POST", headers={"Content-Type": "application/json"},
                                         data=json.dumps({"model": "openai/gpt-6-luna", "context_management": {"x": 1},
                                                          "messages": [{"role": "user", "content": secret_prompt}]}).encode())
        with pytest.raises(urllib.error.HTTPError) as failed:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10)
    assert failed.value.code == 400 and seen[0]["reasoning"] == {"effort": "low"}
    line = json.loads((tmp_path / "ledger.jsonl").read_text())
    assert line["status"] == 400 and line["error"] == "Provider returned error | Unsupported parameter: 'context_management'"
    assert line["sent_keys"] == ["context_management", "messages", "model", "provider", "reasoning"]
    assert secret_prompt not in (tmp_path / "ledger.jsonl").read_text()


def test_a_successful_call_keeps_no_error_and_no_field_names(tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            payload = b'{"provider": "OpenAI", "usage": {"input_tokens": 1, "output_tokens": 1}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        config = gateway_config_from_dict({"listen": "127.0.0.1:0", "upstream": f"http://127.0.0.1:{server.server_address[1]}/api",
                                           "ledger": str(tmp_path / "ledger.jsonl")})
        with Gateway(config, environ={}) as gateway:
            request = urllib.request.Request(gateway.base_url + "/v1/messages", method="POST", headers={"Content-Type": "application/json"},
                                             data=json.dumps({"model": "m", "messages": []}).encode())
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10).read()
    finally:
        server.shutdown()
        server.server_close()
    line = json.loads((tmp_path / "ledger.jsonl").read_text())
    assert line["error"] is None and line["sent_keys"] == []
