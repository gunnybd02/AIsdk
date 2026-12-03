"""The max_tokens fix on a real model: a small max_tokens cuts a real answer, and the run says so (stop) or carries on until the answer
is whole (continue). Runs only with AISDK_LIVE=1."""
import asyncio
import re

import pytest

from aisdk.config_loader import build_agent, config_from_dict
from conftest import HOSTS, MODEL

pytestmark = pytest.mark.live


def agent(max_tokens, **extra):
    options = {"openrouter": {"only": [HOSTS["sail"]], "allow_fallbacks": False}}
    return build_agent(config_from_dict({"model": MODEL, "max_tokens": max_tokens, "provider_options": options, **extra}))


def run(coro):
    return asyncio.run(coro)


def cuts(result):
    return [e for e in result.events if e.type == "answer_truncated"]


def test_a_real_answer_cut_at_max_tokens_is_reported_as_truncated_not_completed(report):
    result = run(agent(60).run("Write a story of about 300 words about a lighthouse keeper."))
    assert result.stop == "truncated" and result.error is None  # before the fix: "completed", even with an empty text
    event = cuts(result)[-1]
    assert event.continuing is False and event.step == 1 and 0 < event.output_tokens <= 80
    assert [e.type for e in result.events][-2:] == ["answer_truncated", "run_finished"]
    report(output_tokens=event.output_tokens, text_chars=len(result.text), cost=result.usage.cost_usd)


def test_continue_carries_a_real_answer_on_until_it_is_whole(report):
    result = run(agent(250, on_max_tokens="continue", max_continuations=8).run(
        "List the whole numbers from 1 to 150, one per line, digits only, nothing else."))
    numbers = [int(n) for n in re.findall(r"^\s*(\d+)\s*$", result.text, re.M)]
    continued = [e for e in cuts(result) if e.continuing]
    report(stop=result.stop, model_calls=result.steps, continuations=len(continued), numbers=len(numbers),
           missing=sorted(set(range(1, 151)) - set(numbers))[:10], repeated=len(numbers) - len(set(numbers)), cost=result.usage.cost_usd)
    assert continued, "the answer must have been cut at least once at 250 tokens"
    assert result.stop == "completed" and result.steps == len(continued) + 1
    assert set(range(1, 151)) <= set(numbers), "the joined pieces hold the whole answer"


def test_an_answer_that_fits_is_not_touched(report):
    result = run(agent(400).run("Reply with exactly one word: pong"))
    assert result.stop == "completed" and not cuts(result) and "pong" in result.text.lower()
    report(cost=result.usage.cost_usd)
