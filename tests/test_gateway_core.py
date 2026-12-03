"""The gateway's pure decisions: routes, body changes, cache marks, reading answers of both wire formats, budget, hosts, ledger."""
import json

import pytest

from aisdk.contract import GatewayCacheConfig, GatewayCall, GatewayRoute
from aisdk.core.cache.capabilities import load_rules
from aisdk.core import gateway as gw

RULES = load_rules()
DEEPSEEK = GatewayRoute(match="deepseek/", hosts=("deepinfra/fp8", "sail-research/fp4/us"))
OPEN = GatewayRoute(match="qwen", hosts=("together",), fallbacks=True)
AUTO = GatewayCacheConfig()

ANTHROPIC = {"model": "deepseek/deepseek-v4.1-flash-1017", "max_tokens": 100, "stream": True,
             "system": [{"type": "text", "text": "You are a coding agent."}, {"type": "text", "text": "cwd: /work"}],
             "messages": [{"role": "user", "content": "fix the bug"},
                          {"role": "assistant", "content": [{"type": "thinking", "thinking": "hm"},
                                                            {"type": "tool_use", "id": "t1", "name": "Read", "input": {}}]},
                          {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "def f(): ..."}]}],
             "metadata": {"user_id": "user_abc_session_42"}}
OPENAI = {"model": "anthropic/claude-haiku-5.5", "stream": True,
          "messages": [{"role": "system", "content": "You are a coding agent."}, {"role": "user", "content": "hello"},
                       {"role": "assistant", "content": "hi"}, {"role": "user", "content": "fix it"}]}


# ---------------------------------------------------------------- routes and rewriting


def test_the_wire_format_comes_from_the_path():
    assert gw.wire_of("/v1/messages?beta=true") == "anthropic" and gw.wire_of("/api/v1/chat/completions") == "openai"
    assert gw.wire_of("/v1/responses") == "responses" and gw.wire_of("/v1/models") == "other"
    assert gw.wire_of("/v1/messages/count_tokens") == "other"


def test_the_first_matching_route_wins_without_case():
    routes = (DEEPSEEK, OPEN, GatewayRoute(match="DeepSeek", hosts=("x",)))
    assert gw.route_for("DeepSeek/DeepSeek-V4", routes) is DEEPSEEK and gw.route_for("qwen/qwen3", routes) is OPEN
    assert gw.route_for("openai/gpt-5", routes) is None and gw.route_for(None, routes) is None


def test_a_route_pins_its_hosts_in_order_and_keeps_other_provider_preferences():
    assert gw.provider_object(DEEPSEEK, {"sort": "price", "order": ["old"]}) == \
        {"sort": "price", "order": ["deepinfra/fp8", "sail-research/fp4/us"], "allow_fallbacks": False,
         "only": ["deepinfra/fp8", "sail-research/fp4/us"]}
    assert gw.provider_object(OPEN) == {"order": ["together"], "allow_fallbacks": True}


def test_rewriting_adds_the_route_and_leaves_everything_else_as_the_harness_wrote_it():
    out, added = gw.rewrite(ANTHROPIC, "anthropic", DEEPSEEK, AUTO, RULES, session="s1")
    assert added == 0, "DeepSeek caches by itself: no marks"
    assert out["provider"]["order"] == ["deepinfra/fp8", "sail-research/fp4/us"] and "prompt_cache_key" not in out
    assert {k: v for k, v in out.items() if k != "provider"} == ANTHROPIC and "provider" not in ANTHROPIC


def test_the_cache_key_is_sent_only_when_asked_and_known():
    keyed = GatewayCacheConfig(key=True)
    assert gw.rewrite(ANTHROPIC, "anthropic", None, keyed, RULES, session="s1")[0]["prompt_cache_key"] == "s1"
    assert "prompt_cache_key" not in gw.rewrite(ANTHROPIC, "anthropic", None, keyed, RULES, session=None)[0]


def test_no_route_and_no_marks_means_the_body_is_unchanged_and_other_wires_are_never_changed():
    plain = {**ANTHROPIC, "model": "openai/gpt-5"}
    assert gw.rewrite(plain, "anthropic", None, AUTO, RULES) == (plain, 0)
    assert gw.rewrite({**OPENAI, "input": "x"}, "responses", DEEPSEEK, AUTO, RULES) == ({**OPENAI, "input": "x"}, 0)
    assert gw.rewrite(ANTHROPIC, "other", DEEPSEEK, AUTO, RULES) == (ANTHROPIC, 0)


def test_the_session_comes_from_a_header_then_the_request_s_user_field():
    assert gw.session_of(ANTHROPIC, {"X-Session-Id": "hdr"}) == "hdr"
    assert gw.session_of(ANTHROPIC, {}) == "user_abc_session_42"
    assert gw.session_of({"user": "u9"}, {}) == "u9" and gw.session_of({}, {}) is None


# ---------------------------------------------------------------- cache marks


def marks(body):
    return json.dumps(body).count('"cache_control"')


def test_claude_through_the_anthropic_wire_gets_marks_on_the_system_and_the_last_two_messages():
    body = {**ANTHROPIC, "model": "anthropic/claude-haiku-5.5"}
    out, added = gw.rewrite(body, "anthropic", None, AUTO, RULES)
    assert added == 3 == marks(out)
    assert "cache_control" in out["system"][-1] and "cache_control" not in out["system"][0]
    assert out["messages"][-1]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assistant = out["messages"][-2]["content"]
    assert "cache_control" not in assistant[0] and "cache_control" in assistant[1], "a thinking block is never marked"
    assert "cache_control" not in json.dumps(out["messages"][0]) and marks(body) == 0


def test_claude_through_the_openai_wire_turns_strings_into_marked_text_parts():
    out, added = gw.rewrite(OPENAI, "openai", None, AUTO, RULES)
    assert added == 3
    assert out["messages"][0]["content"] == [{"type": "text", "text": "You are a coding agent.", "cache_control": {"type": "ephemeral"}}]
    assert out["messages"][3]["content"][0]["cache_control"] and out["messages"][2]["content"][0]["cache_control"]
    assert out["messages"][1] == OPENAI["messages"][1]


def test_marks_respect_the_family_s_maximum_and_the_hour_long_ttl():
    gemini = {**OPENAI, "model": "google/gemini-3-pro"}
    out, added = gw.rewrite(gemini, "openai", None, GatewayCacheConfig(ttl="1h"), RULES)
    assert added == 1 == marks(out) and '"ttl"' not in json.dumps(out), "gemini allows one mark and no 1h ttl"
    out, _ = gw.rewrite(OPENAI, "openai", None, GatewayCacheConfig(ttl="1h"), RULES)
    assert json.dumps(out).count('"ttl": "1h"') == 3


def test_a_request_with_marks_of_its_own_or_marks_off_is_not_touched():
    already = {**ANTHROPIC, "model": "anthropic/claude-haiku-5.5",
               "system": [{"type": "text", "text": "x", "cache_control": {"type": "ephemeral"}}]}
    assert gw.rewrite(already, "anthropic", None, AUTO, RULES) == (already, 0)
    off = GatewayCacheConfig(marks="none")
    assert gw.rewrite({**ANTHROPIC, "model": "anthropic/claude-haiku-5.5"}, "anthropic", None, off, RULES)[1] == 0


def test_empty_content_is_not_marked():
    out, added = gw.add_marks({"messages": [{"role": "user", "content": ""}, {"role": "user", "content": []}]}, "openai", 4)
    assert added == 0 and marks(out) == 0


# ---------------------------------------------------------------- reading answers


def sse(*events):
    return [f"data: {json.dumps(e)}\n".encode() if not isinstance(e, str) else f"{e}\n".encode() for e in events]


def test_an_anthropic_stream_gives_host_model_tokens_and_cost():
    reader = gw.AnswerReader("anthropic")
    for line in sse("event: message_start", {"type": "message_start", "message": {"model": "deepseek/x", "provider": "DeepInfra",
                                                                                   "usage": {"input_tokens": 0}}},
                    {"type": "content_block_delta", "delta": {"text": "hi"}}, "",
                    {"type": "message_delta", "usage": {"input_tokens": 300, "cache_read_input_tokens": 11000,
                                                        "cache_creation_input_tokens": None, "output_tokens": 50, "cost": 0.00021}}):
        reader.line(line)
    assert reader.seen == gw.Observed("DeepInfra", "deepseek/x", 11300, 11000, 0, 50, 0.00021)


def test_an_openai_stream_gives_its_usage_in_the_last_chunk_and_ignores_done():
    reader = gw.AnswerReader("openai")
    for line in sse({"id": "1", "provider": "Sail Research", "model": "deepseek/x", "choices": [{"delta": {"content": "hi"}}]},
                    {"id": "1", "provider": "Sail Research", "choices": [], "usage": {
                        "prompt_tokens": 12000, "completion_tokens": 30, "cost": 0.0001,
                        "prompt_tokens_details": {"cached_tokens": 11500, "cache_write_tokens": 100}}}, "data: [DONE]", ": keepalive"):
        reader.line(line)
    assert reader.seen == gw.Observed("Sail Research", "deepseek/x", 12000, 11500, 100, 30, 0.0001)


def test_whole_bodies_of_both_wires_are_read():
    anthropic = gw.AnswerReader("anthropic")
    anthropic.body(json.dumps({"provider": "Particle AI", "model": "m", "usage": {
        "input_tokens": 36, "output_tokens": 63, "cache_read_input_tokens": 0, "cost": 0.000057915}}).encode())
    assert anthropic.seen == gw.Observed("Particle AI", "m", 36, 0, 0, 63, 0.000057915)
    openai = gw.AnswerReader("openai")
    openai.body(json.dumps({"provider": "Wafer", "model": "m", "usage": {"prompt_tokens": 10, "completion_tokens": 2}}).encode())
    assert openai.seen == gw.Observed("Wafer", "m", 10, 0, 0, 2, None)
    broken = gw.AnswerReader("openai")
    broken.body(b"not json")
    broken.line(b"data: {not json")
    assert broken.seen == gw.Observed()


def test_a_responses_stream_is_read_from_its_completed_event():
    reader = gw.AnswerReader("responses")
    for line in sse({"type": "response.completed", "response": {"model": "openai/gpt-5", "provider": "OpenAI", "usage": {
            "input_tokens": 900, "output_tokens": 12, "input_tokens_details": {"cached_tokens": 800}, "cost": 0.002}}}):
        reader.line(line)
    assert reader.seen == gw.Observed("OpenAI", "openai/gpt-5", 900, 800, 0, 12, 0.002)


# ---------------------------------------------------------------- budget, hosts, ledger


def call(**kw):
    return GatewayCall(**{"ts": 0.0, "wire": "anthropic", "path": "/v1/messages", "status": 200, **kw})


def test_the_budget_counts_known_costs_and_refuses_in_each_wire_s_format():
    calls = [call(cost_usd=0.4), call(cost_usd=None), call(cost_usd=0.7)]
    assert gw.spent(calls) == pytest.approx(1.1)
    assert gw.over_budget(1.1, 1.0) and gw.over_budget(1.0, 1.0) and not gw.over_budget(0.99, 1.0) and not gw.over_budget(9, None)
    status, body = gw.refusal("anthropic", 1.1, 1.0)
    data = json.loads(body)
    assert status == 402 and data["type"] == "error" and "budget of $1.00 is spent" in data["error"]["message"]
    status, body = gw.refusal("openai", 1.1, 1.0)
    assert status == 402 and json.loads(body)["error"]["code"] == "budget_exceeded"


def test_a_change_of_host_is_seen_per_conversation():
    hosts = gw.HostTracker()
    assert hosts.see("s1", "DeepInfra") is None and hosts.see("s1", "DeepInfra") == "DeepInfra"
    assert hosts.see("s1", "Sail Research") == "DeepInfra" and hosts.see("s2", "Wafer") is None
    assert hosts.see(None, "Wafer") is None and hosts.see("s1", None) is None


def test_the_summary_groups_by_model_and_host_most_expensive_first():
    calls = [call(model="m", host="A", input_tokens=100, cache_read_tokens=90, output_tokens=5, cost_usd=0.01),
             call(model="m", host="A", input_tokens=100, cache_read_tokens=0, output_tokens=5, cost_usd=0.02, previous_host="B"),
             call(model="m", host="B", input_tokens=50, output_tokens=1, cost_usd=0.001),
             call(model="m", status=402, refused="budget"), call(model="m", host="B", status=500),
             call(model="m", host="B", output_tokens=1)]
    rows = gw.summarize(calls)
    assert [(r.model, r.host) for r in rows] == [("m", "A"), ("m", "B"), ("m", "refused")]
    a, b, refused = rows
    assert (a.calls, a.input_tokens, a.cache_read_tokens, a.host_changes, a.hit_rate) == (2, 200, 90, 1, 0.45)
    assert a.cost_usd == pytest.approx(0.03) and (b.calls, b.errors, b.unpriced) == (3, 1, 1) and refused.refused == 1


def test_a_ledger_line_cut_short_is_skipped():
    good = call(model="m", cost_usd=0.1).model_dump_json()
    assert [c.model for c in gw.read_ledger([good, "", '{"ts": 1, "wire"', good])] == ["m", "m"]
