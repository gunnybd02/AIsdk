"""Cache rules follow the MODEL, not the API that carries it: Claude needs marks whether it is called directly or through OpenRouter,
the models whose host caches by itself get no marks but keep their key, and a rules file from before families still reads."""
import json

import pytest

from aisdk.contract import Message, ModelRequest, TextPart, ToolSpec
from aisdk.contract.config import CacheConfig
from aisdk.contract.errors import ConfigError
from aisdk.core.cache import apply_cache_policy, load_rules, rules_from_dict

RULES = load_rules()
AUTO = CacheConfig()


def request(model, turns=2):
    messages = []
    for i in range(turns):
        messages += [Message.user(f"question {i}"), Message.assistant(f"answer {i}")]
    messages.append(Message.user("last"))
    return ModelRequest(model=model, messages=tuple(messages), system=(TextPart(text="sys"),),
                        tools=(ToolSpec(name="t"),), cache_key="session-1")


def marks(req):
    found = [("tool", t.name) for t in req.tools if t.cache_breakpoint]
    found += [("system", p.text) for p in req.system if p.cache_breakpoint]
    found += [(m.role, p.text if hasattr(p, "text") else p.content) for m in req.messages for p in m.content
              if getattr(p, "cache_breakpoint", False)]
    return found


@pytest.mark.parametrize("model", ["anthropic/claude-sonnet-5-5", "openrouter/anthropic/claude-haiku-5.5",
                                   "openrouter/anthropic/CLAUDE-OPUS", "somehost/claude-local"])
def test_every_claude_model_gets_up_to_four_marks_whichever_api_carries_it(model):
    out = apply_cache_policy(request(model), RULES, AUTO)
    assert len(marks(out)) == 4 and out.cache_ttl == "5m"


def test_the_one_hour_lifetime_reaches_claude_through_openrouter_too():
    out = apply_cache_policy(request("openrouter/anthropic/claude-x"), RULES, CacheConfig(ttl="1h"))
    assert out.cache_ttl == "1h"


def test_gemini_through_openrouter_gets_one_mark_on_the_tail():
    out = apply_cache_policy(request("openrouter/google/gemini-2.5-flash"), RULES, AUTO)
    assert marks(out) == [("user", "last")]


def test_qwen_through_openrouter_gets_marks():
    assert len(marks(apply_cache_policy(request("openrouter/qwen/qwen3-coder"), RULES, AUTO))) == 4


@pytest.mark.parametrize("model", ["openrouter/deepseek/deepseek-v4.1-flash-1017", "openrouter/openai/gpt-5", "openrouter/x-ai/grok-4",
                                   "openrouter/moonshotai/kimi-k2", "deepseek/deepseek-chat", "gemini/gemini-2.5-pro"])
def test_models_whose_host_caches_by_itself_get_no_marks_and_keep_their_key(model):
    out = apply_cache_policy(request(model), RULES, AUTO)
    assert marks(out) == [] and out.cache_key == "session-1" and out.cache_ttl is None


def test_a_family_with_via_applies_only_through_those_providers():
    assert RULES.for_model("gemini/gemini-2.5-pro").kind == "implicit", "gemini direct: the provider rule"
    assert RULES.for_model("openrouter/google/gemini-2.5-pro").kind == "breakpoints"


def test_marks_already_on_a_request_are_taken_off_for_a_model_that_needs_none():
    marked = apply_cache_policy(request("openrouter/anthropic/claude-x"), RULES, AUTO)
    out = apply_cache_policy(marked.model_copy(update={"model": "openrouter/deepseek/x"}), RULES, AUTO)
    assert marks(out) == [] and out.cache_key == "session-1"


def test_cache_mode_none_still_takes_everything_off():
    out = apply_cache_policy(request("openrouter/anthropic/claude-x"), RULES, CacheConfig(mode="none"))
    assert marks(out) == [] and out.cache_key is None and out.cache_ttl is None


def test_a_model_with_no_rule_at_all_is_left_alone():
    req = request("nobody/some-model")
    assert apply_cache_policy(req, RULES, AUTO) == req


def test_the_first_matching_family_wins_and_the_family_beats_the_provider():
    rules = rules_from_dict({"providers": {"p": {"kind": "implicit"}},
                             "families": [{"match": "alpha", "kind": "breakpoints", "max_breakpoints": 1},
                                          {"match": "alp", "kind": "breakpoints", "max_breakpoints": 3}]})
    assert rules.for_model("p/the-alpha-model").max_breakpoints == 1 and rules.for_model("p/other").kind == "implicit"


def test_a_rules_file_without_families_reads_as_before():
    old = {"version": 1, "providers": {"anthropic": {"kind": "breakpoints", "max_breakpoints": 4, "ttls": ["5m", "1h"]}}}
    rules = rules_from_dict(old)
    assert rules.families == () and rules.for_model("anthropic/claude-x").kind == "breakpoints"
    assert rules.for_model("openrouter/anthropic/claude-x") is None, "the old file knew nothing of families"


@pytest.mark.parametrize("families, message", [("x", "must be a list"), ([{"kind": "implicit"}], "needs a 'match'"),
                                               ([{"match": "a", "kind": "magic"}], "needs a 'kind'"),
                                               ([{"match": "a", "kind": "breakpoints"}], "max_breakpoints"),
                                               ([{"match": "a", "kind": "implicit", "via": "openrouter"}], "bad 'via'")])
def test_a_wrong_family_says_what_is_wrong(families, message):
    with pytest.raises(ConfigError, match=message):
        rules_from_dict({"providers": {}, "families": families})


def test_the_shipped_file_names_the_three_families_that_need_marks():
    data = json.loads((__import__("pathlib").Path(__file__).resolve().parents[1] / "src/aisdk/core/cache/rules.json").read_text())
    assert [f["match"] for f in data["families"]] == ["claude", "gemini", "qwen"] and data["version"] == 2
    assert data["providers"]["openrouter"] == {"kind": "implicit"}
