"""Usage and cost on one convention, and the hit rate."""
import pytest

from aisdk.contract import Budget, Price, Usage
from aisdk.contract.errors import ConfigError
from aisdk.core import Agent, function_tool
from aisdk.core.cache import (
    PricingMiddleware, call_hit_rates, compute_cost, price_for, usage_from_anthropic, usage_from_deepseek,
    usage_from_gemini, usage_from_openai, usage_from_provider,
)
from aisdk.testkit import FakeModel, text_response, tool_call_response


def test_anthropic_reports_the_input_without_the_cache_so_the_total_is_the_sum_of_three_numbers():
    usage = usage_from_anthropic({"input_tokens": 50, "cache_read_input_tokens": 1000,
                                  "cache_creation_input_tokens": 200, "output_tokens": 30})
    assert (usage.input_tokens, usage.cache_read_tokens, usage.cache_write_tokens, usage.output_tokens) == (1250, 1000, 200, 30)
    assert usage.cache_hit_rate == pytest.approx(0.8)
    assert usage.cost_usd is None


def test_openai_reports_the_total_and_says_how_many_of_it_were_cached_in_chat_and_in_responses():
    chat = usage_from_openai({"prompt_tokens": 1250, "completion_tokens": 30, "prompt_tokens_details": {"cached_tokens": 1000}})
    responses = usage_from_openai({"input_tokens": 1250, "output_tokens": 30, "input_tokens_details": {"cached_tokens": 1000}})
    assert chat == responses
    assert (chat.input_tokens, chat.cache_read_tokens, chat.output_tokens) == (1250, 1000, 30)
    written = usage_from_openai({"input_tokens": 1250, "output_tokens": 1, "cache_write_tokens": 100,
                                 "input_tokens_details": {"cached_tokens": 1000}})
    assert written.cache_write_tokens == 100


def test_the_same_traffic_reported_in_the_two_ways_gives_the_same_usage():
    anthropic = usage_from_anthropic({"input_tokens": 50, "cache_read_input_tokens": 1000, "output_tokens": 30})
    openai = usage_from_openai({"prompt_tokens": 1050, "completion_tokens": 30, "prompt_tokens_details": {"cached_tokens": 1000}})
    assert anthropic == openai
    assert anthropic.cache_hit_rate == openai.cache_hit_rate == pytest.approx(1000 / 1050)


def test_deepseek_reports_hits_and_misses_and_gemini_reports_a_cached_count():
    deepseek = usage_from_deepseek({"prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200, "completion_tokens": 10})
    assert (deepseek.input_tokens, deepseek.cache_read_tokens, deepseek.cache_write_tokens) == (1000, 800, 0)
    assert usage_from_deepseek({"prompt_tokens": 40, "completion_tokens": 1}).input_tokens == 40
    gemini = usage_from_gemini({"promptTokenCount": 1000, "cachedContentTokenCount": 800, "candidatesTokenCount": 10})
    assert (gemini.input_tokens, gemini.cache_read_tokens, gemini.output_tokens) == (1000, 800, 10)


def test_a_cached_count_that_is_larger_than_the_total_is_cut_to_the_total():
    usage = usage_from_openai({"prompt_tokens": 10, "prompt_tokens_details": {"cached_tokens": 99}})
    assert usage.cache_read_tokens == 10
    assert usage_from_gemini({"promptTokenCount": 5, "cachedContentTokenCount": 9}).cache_read_tokens == 5


def test_missing_odd_or_negative_fields_count_as_zero():
    assert usage_from_anthropic({}) == Usage()
    assert usage_from_openai({"prompt_tokens": None, "completion_tokens": "7", "prompt_tokens_details": None}) == Usage()
    assert usage_from_anthropic({"input_tokens": -5, "output_tokens": True}) == Usage()


def test_the_reader_is_chosen_by_provider_and_an_unknown_provider_is_an_error():
    assert usage_from_provider("anthropic", {"input_tokens": 3}).input_tokens == 3
    assert usage_from_provider("openai", {"prompt_tokens": 4}).input_tokens == 4
    assert usage_from_provider("deepseek", {"prompt_tokens": 5}).input_tokens == 5
    assert usage_from_provider("gemini", {"promptTokenCount": 6}).input_tokens == 6
    with pytest.raises(ConfigError, match="mystery"):
        usage_from_provider("mystery", {})


# --- cost ----------------------------------------------------------------------------------------------------------
PRICE = Price(input_per_mtok=3.0, output_per_mtok=15.0, cache_read_per_mtok=0.3, cache_write_per_mtok=3.75)


def test_the_cost_adds_plain_input_cache_reads_cache_writes_and_output_at_their_own_prices():
    usage = Usage(input_tokens=1250, output_tokens=30, cache_read_tokens=1000, cache_write_tokens=200)
    assert compute_cost(usage, PRICE) == pytest.approx((50 * 3.0 + 1000 * 0.3 + 200 * 3.75 + 30 * 15.0) / 1e6)
    assert compute_cost(Usage(), PRICE) == 0.0


def test_a_price_with_no_cache_price_charges_cached_tokens_as_plain_input_which_can_only_overstate():
    price = Price(input_per_mtok=3.0, output_per_mtok=15.0)
    usage = Usage(input_tokens=1000, output_tokens=0, cache_read_tokens=900, cache_write_tokens=50)
    assert compute_cost(usage, price) == pytest.approx(1000 * 3.0 / 1e6)


def test_with_no_price_the_cost_is_unknown_and_not_zero():
    assert compute_cost(Usage(input_tokens=1000, output_tokens=10), None) is None
    assert compute_cost(Usage(), None) is None


def test_a_price_is_found_by_the_whole_model_string_and_then_by_the_name_alone():
    exact, named = Price(input_per_mtok=1, output_per_mtok=2), Price(input_per_mtok=5, output_per_mtok=6)
    prices = {"a/m": exact, "n": named}
    assert price_for("a/m", prices) is exact
    assert price_for("b/n", prices) is named
    assert price_for("a/other", prices) is None


def run_priced(prices, budget=None, rounds=1):
    """A run of ``rounds`` tool calls and then a final answer; every call uses 1M input and 100k output tokens."""
    @function_tool
    def ping() -> str:
        """Ping."""
        return "pong"

    usage = Usage(input_tokens=1_000_000, output_tokens=100_000)
    model = FakeModel([tool_call_response(("ping", {}), usage=usage)] * rounds + [text_response("done", usage=usage)])
    agent = Agent(model="fake/x", providers=[model], tools=[ping], middleware=[PricingMiddleware(prices)],
                  budget=budget or Budget())
    return agent.run_sync("go")


def test_the_pricing_middleware_fills_in_the_cost_of_every_answer_and_the_run_adds_them_up():
    result = run_priced({"fake/x": Price(input_per_mtok=2.0, output_per_mtok=10.0)})
    assert result.usage.cost_usd == pytest.approx(2 * (2.0 + 1.0))
    answered = [e.usage.cost_usd for e in result.events if e.type == "model_responded"]
    assert answered == [pytest.approx(3.0), pytest.approx(3.0)]


def test_with_no_price_for_the_model_the_cost_of_the_run_stays_unknown():
    assert run_priced({"other/y": Price(input_per_mtok=2.0, output_per_mtok=10.0)}).usage.cost_usd is None


def test_a_cost_cap_with_no_price_stops_the_run_because_it_could_not_be_kept():
    result = run_priced({}, budget=Budget(max_steps=None, max_usd=10.0))
    assert result.stop == "budget" and result.steps == 1
    assert [e for e in result.events if e.type == "budget_exceeded"][0].used is None


def test_a_cost_cap_with_a_price_is_kept():
    prices = {"fake/x": Price(input_per_mtok=2.0, output_per_mtok=10.0)}
    result = run_priced(prices, budget=Budget(max_steps=None, max_usd=4.0), rounds=3)  # each call costs 3.0
    assert result.stop == "budget" and result.steps == 2, "stopped after the second call, which took the cost to 6.0"
    assert [e for e in result.events if e.type == "budget_exceeded"][0].used == pytest.approx(6.0)
    finished = run_priced(prices, budget=Budget(max_steps=None, max_usd=4.0))  # one tool round, then the final answer
    assert finished.stop == "completed", "a run that ends on its own is not stopped for cost it already spent"


def test_the_hit_rate_of_each_call_is_read_from_the_events():
    first = tool_call_response(("ping", {}), usage=Usage(input_tokens=1000, cache_read_tokens=0, cache_write_tokens=900))
    second = text_response("done", usage=Usage(input_tokens=1100, cache_read_tokens=900))
    third = Usage()

    @function_tool
    def ping() -> str:
        """Ping."""
        return "pong"

    result = Agent(model="fake/x", providers=[FakeModel([first, second])], tools=[ping]).run_sync("go")
    assert call_hit_rates(result.events) == [0.0, pytest.approx(900 / 1100)]
    assert third.cache_hit_rate is None
