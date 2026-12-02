"""Context compaction: what is sent is shortened, pairs stay whole, the start is stable, summaries are paid once."""
import asyncio

import pytest

from aisdk.contract import Message, TextPart, ToolCallPart, ToolResultPart
from aisdk.contract.config import ContextConfig
from aisdk.contract.events import ContextCompacted
from aisdk.contract.model import ModelRequest
from aisdk.contract.usage import Usage
from aisdk.core.context import CLEARED, SUMMARY_HEADER, context_middleware, estimate_tokens
from aisdk.core.pipeline import event_sink
from aisdk.testkit import FakeModel, text_response


def run(coro):
    return asyncio.run(coro)


def turn(i, size=40):
    """A user question, a tool call, its result, and an answer: four messages."""
    return [Message.user(f"question {i} " + "x" * size),
            Message(role="assistant", content=(ToolCallPart(id=f"c{i}", name="look", arguments={"n": i}),)),
            Message(role="user", content=(ToolResultPart(call_id=f"c{i}", content="r" * size),)),
            Message.assistant(f"answer {i}")]


def conversation(turns, size=40):
    out = []
    for i in range(turns):
        out += turn(i, size)
    return out


class Rig:
    """A middleware in front of a model that records what it is sent, and the events the middleware emitted."""

    def __init__(self, config, summaries=()):
        self.model = FakeModel([text_response("ok", usage=Usage(input_tokens=100, output_tokens=10))] * 20)
        self.events = []
        self.summary_requests = []
        script = list(summaries)

        async def summarize(request):
            self.summary_requests.append(request)
            return text_response(script.pop(0) if script else "S", usage=Usage(input_tokens=50, output_tokens=7))

        self.mw = context_middleware(config, summarize)

    def call(self, messages, system=()):
        async def go():
            token = event_sink.set(self.events.append)
            try:
                return await self.mw(ModelRequest(model="fake/m", messages=tuple(messages), system=tuple(system)),
                                     self.model.complete)
            finally:
                event_sink.reset(token)
        return run(go())

    @property
    def sent(self):
        return self.model.requests[-1].messages


def cfg(**kw):
    return ContextConfig(**{"strategy": "window", "max_tokens": 100, "keep_recent": 4, "chunk": 4, **kw})


# --- when nothing happens ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("strategy", ["none", "clear_tool_results", "window", "summarize"])
def test_a_conversation_below_the_threshold_is_sent_untouched(strategy):
    rig = Rig(cfg(strategy=strategy, max_tokens=100000))
    messages = conversation(5)
    rig.call(messages)
    assert list(rig.sent) == messages and rig.events == []


def test_strategy_none_and_no_limit_never_change_anything_however_long():
    messages = conversation(30, 400)
    for config in (cfg(strategy="none"), cfg(max_tokens=None)):
        rig = Rig(config)
        rig.call(messages)
        assert list(rig.sent) == messages and rig.events == []


def test_summarize_without_a_summarizer_is_refused_at_build_time():
    with pytest.raises(ValueError, match="needs a summarizer"):
        context_middleware(ContextConfig(strategy="summarize", max_tokens=10))


# --- window -----------------------------------------------------------------------------------------------------------
def test_window_drops_the_oldest_turns_starts_with_a_plain_user_message_and_keeps_the_recent_ones():
    rig = Rig(cfg())
    messages = conversation(10)
    rig.call(messages)
    sent = rig.sent
    assert len(sent) < len(messages) and list(sent) == messages[len(messages) - len(sent):]
    assert sent[0].role == "user" and not any(isinstance(p, ToolResultPart) for p in sent[0].content)
    assert len(sent) >= 4
    event = rig.events[0]
    assert isinstance(event, ContextCompacted) and event.strategy == "window"
    assert event.dropped_messages == len(messages) - len(sent) and event.tokens_after < event.tokens_before


def test_no_cut_ever_separates_a_tool_call_from_its_result():
    for turns in range(3, 14):
        rig = Rig(cfg(chunk=1, keep_recent=1))
        rig.call(conversation(turns))
        ids_called = {p.id for m in rig.sent for p in m.content if isinstance(p, ToolCallPart)}
        ids_back = {p.call_id for m in rig.sent for p in m.content if isinstance(p, ToolResultPart)}
        assert ids_called == ids_back, turns
        assert rig.sent[0].role == "user" and not any(isinstance(p, ToolResultPart) for p in rig.sent[0].content)


def test_the_stored_messages_are_not_changed():
    messages = conversation(10)
    copy = list(messages)
    Rig(cfg()).call(messages)
    assert messages == copy


def test_the_system_text_counts_toward_the_size():
    system = [TextPart(text="s" * 4000)]
    rig = Rig(cfg(max_tokens=1200))
    rig.call(conversation(2), system)
    assert list(rig.sent) == conversation(2)
    rig2 = Rig(cfg(max_tokens=1000))
    rig2.call(conversation(8), system)
    assert len(rig2.sent) < 32


# --- the start stays the same between cuts ----------------------------------------------------------------------------
def test_the_start_of_what_is_sent_moves_only_in_whole_chunks_as_the_conversation_grows_one_message_at_a_time():
    rig = Rig(cfg(chunk=4, keep_recent=2, max_tokens=120))
    everything = conversation(14)
    cuts = []
    for size in range(36, 52):
        rig.call(everything[:size])
        cuts.append(size - len(rig.sent))
    assert len(set(cuts)) < len(cuts) / 2, f"the cut must not move on every call: {cuts}"
    assert sorted(set(cuts)) == sorted(set(cuts)) and all(b >= a for a, b in zip(cuts, cuts[1:]))


def test_when_a_cut_does_not_move_the_sent_messages_only_grow_at_the_end():
    rig = Rig(cfg(chunk=8, keep_recent=2, max_tokens=150))
    previous = None
    grew = 0
    for turns in range(8, 14):
        rig.call(conversation(turns))
        sent = list(rig.sent)
        if previous is not None and sent[0] == previous[0]:
            assert sent[: len(previous)] == previous
            grew += 1
        previous = sent
    assert grew >= 2


# --- clear_tool_results -----------------------------------------------------------------------------------------------
def test_clear_tool_results_replaces_old_results_by_a_note_and_keeps_everything_else():
    rig = Rig(cfg(strategy="clear_tool_results"))
    messages = conversation(10)
    rig.call(messages)
    sent = rig.sent
    assert len(sent) == len(messages)
    assert [m.role for m in sent] == [m.role for m in messages]
    cleared = [p for m in sent for p in m.content if isinstance(p, ToolResultPart) and p.content == CLEARED]
    assert cleared and all(p.call_id for p in cleared)
    assert sent[-1] == messages[-1] and sent[-2] == messages[-2], "the latest messages keep their results"
    assert [m.text for m in sent] == [m.text for m in messages]
    event = rig.events[0]
    assert event.strategy == "clear_tool_results" and event.dropped_messages == 0 and event.tokens_after < event.tokens_before


def test_clear_tool_results_keeps_the_error_flag():
    messages = conversation(10)
    messages[2] = Message(role="user", content=(ToolResultPart(call_id="c0", content="boom" * 30, is_error=True),))
    rig = Rig(cfg(strategy="clear_tool_results"))
    rig.call(messages)
    part = rig.sent[2].content[0]
    assert part.content == CLEARED and part.is_error is True


# --- summarize --------------------------------------------------------------------------------------------------------
def test_summarize_puts_a_summary_in_the_first_user_message_and_asks_the_model_once():
    rig = Rig(cfg(strategy="summarize", summary_model="fake/cheap"), summaries=["they talked about looking things up"])
    messages = conversation(10)
    response = rig.call(messages)
    sent = rig.sent
    assert sent[0].role == "user" and sent[1].role != "user" or sent[1].role == "assistant"
    assert sent[0].content[0].text.startswith(SUMMARY_HEADER) and "looking things up" in sent[0].content[0].text
    assert any(isinstance(p, TextPart) and p.text.startswith("question") for p in sent[0].content)
    assert len(rig.summary_requests) == 1 and rig.summary_requests[0].model == "fake/cheap"
    assert "question 0" in rig.summary_requests[0].messages[0].text
    assert response.usage.input_tokens == 150 and response.usage.output_tokens == 17, "the summary is paid for in the usage"
    event = rig.events[0]
    assert event.strategy == "summarize" and event.summary_tokens > 0


def test_the_summary_model_defaults_to_the_model_of_the_request():
    rig = Rig(cfg(strategy="summarize"))
    rig.call(conversation(10))
    assert rig.summary_requests[0].model == "fake/m"


def test_the_same_cut_reuses_the_summary_and_is_not_paid_for_again():
    rig = Rig(cfg(strategy="summarize", chunk=4, keep_recent=2))
    messages = conversation(10)
    first = rig.call(messages)
    second = rig.call(messages)
    assert len(rig.summary_requests) == 1
    assert first.usage.input_tokens == 150 and second.usage.input_tokens == 100
    assert rig.model.requests[0].messages == rig.model.requests[1].messages, "identical start: the cache can hit"


def test_a_new_cut_makes_a_new_summary_that_covers_more():
    rig = Rig(cfg(strategy="summarize", chunk=4, keep_recent=2, max_tokens=100))
    rig.call(conversation(10))
    rig.call(conversation(16))
    assert len(rig.summary_requests) == 2
    assert len(rig.summary_requests[1].messages[0].text) > len(rig.summary_requests[0].messages[0].text)


def test_a_summary_that_comes_back_empty_still_leaves_a_valid_conversation():
    rig = Rig(cfg(strategy="summarize"), summaries=["   "])
    rig.call(conversation(10))
    assert rig.sent[0].role == "user" and "nothing to remember" in rig.sent[0].content[0].text


def test_a_failing_summarizer_fails_the_call_instead_of_sending_a_wrong_conversation():
    async def broken(request):
        raise RuntimeError("summary model down")

    mw = context_middleware(cfg(strategy="summarize"), broken)
    model = FakeModel([text_response("ok")])
    with pytest.raises(RuntimeError, match="summary model down"):
        run(mw(ModelRequest(model="fake/m", messages=tuple(conversation(10))), model.complete))
    assert model.calls == 0


def test_estimate_counts_text_tool_arguments_and_results():
    assert estimate_tokens([]) == 0
    assert estimate_tokens([Message.user("a" * 400)]) == 100
    assert estimate_tokens(conversation(1, 400)) > 200
