"""Structured output in a run, with a scripted model: right at once, wrong then right, wrong for good; other tools before the
answer; the three modes; events, usage, durable runs; and a run without output that is exactly as before."""
import json
from typing import Literal

import pytest
from pydantic import BaseModel, Field

from aisdk.contract import Budget, OutputConfig
from aisdk.contract.errors import ConfigError
from aisdk.core import Agent, function_tool
from aisdk.core.output import OutputSpec
from aisdk.core.runstore import InMemoryRunStore
from aisdk.core.session import InMemorySessionStore
from aisdk.testkit import FakeModel, text_response, tool_call_response


class Invoice(BaseModel):
    number: str
    total: float = Field(gt=0)
    currency: Literal["USD", "EUR", "VND"]


GOOD = {"number": "A-1", "total": 12.5, "currency": "EUR"}
WRONG = {"number": "A-1", "total": -3, "currency": "GBP"}


def agent(script, tools=(), **kw):
    model = FakeModel(script)
    return Agent(model="fake/x", providers=[model], tools=list(tools), **kw), model


def kinds(result, kind):
    return [e for e in result.events if e.type == kind]


# ---------------------------------------------------------------- tool mode


def test_a_right_answer_through_the_output_tool_ends_the_run_with_typed_output():
    a, model = agent([tool_call_response(("final_result", GOOD))])
    result = a.run_sync("extract the invoice", output=Invoice)
    assert result.stop == "completed" and result.output == GOOD and result.output_as(Invoice) == Invoice(**GOOD)
    assert json.loads(result.text) == GOOD, "with no text of its own, the text is the output as JSON"
    request = model.requests[0]
    assert [t.name for t in request.tools] == ["final_result"] and request.tools[0].input_schema == Invoice.model_json_schema()
    assert "calling the final_result tool" in request.system[-1].text and request.tool_choice is None
    (accepted,) = kinds(result, "output_accepted")
    assert (accepted.step, accepted.source, accepted.rejected) == (1, "tool", 0) and not kinds(result, "output_rejected")
    last = result.messages[-1]
    assert last.role == "user" and last.content[0].content.startswith("Received"), "the tool call is closed in the transcript"


def test_a_wrong_answer_goes_back_with_its_errors_and_the_fixed_one_is_taken():
    a, model = agent([tool_call_response(("final_result", WRONG)), tool_call_response(("final_result", GOOD))])
    result = a.run_sync("extract", output=Invoice)
    assert result.stop == "completed" and result.output == GOOD and result.steps == 2
    sent_back = model.requests[1].messages[-1].content[0]
    assert sent_back.is_error and "$.total" in sent_back.content and "$.currency" in sent_back.content
    assert "Call final_result again" in sent_back.content and model.requests[1].tool_choice == "final_result"
    (rejected,) = kinds(result, "output_rejected")
    assert (rejected.step, rejected.attempt, rejected.source) == (1, 1, "tool") and len(rejected.errors) == 2
    assert kinds(result, "output_accepted")[0].rejected == 1
    assert result.usage.input_tokens == 20, "both calls are counted"


def test_an_answer_that_never_fits_ends_as_invalid_output_after_the_retries():
    a, _ = agent([tool_call_response(("final_result", WRONG))] * 3)
    result = a.run_sync("extract", output=OutputSpec.from_model(Invoice, max_retries=2))
    assert result.stop == "invalid_output" and result.output is None and result.steps == 3
    assert "did not fit the output schema after 3 tries" in result.error
    assert [e.attempt for e in kinds(result, "output_rejected")] == [1, 2, 3]
    assert kinds(result, "run_finished")[0].stop == "error", "the event keeps its pinned stops"
    with pytest.raises(ValueError):
        result.output_as(Invoice)


def test_other_tools_run_first_and_the_answer_comes_after():
    @function_tool
    def lookup(number: str) -> str:
        """Find an invoice."""
        return "invoice A-1: 12.5 EUR"

    a, model = agent([tool_call_response(("lookup", {"number": "A-1"})), tool_call_response(("final_result", GOOD))], tools=[lookup])
    result = a.run_sync("find and extract A-1", output=Invoice)
    assert result.output == GOOD and [e.name for e in kinds(result, "tool_requested")] == ["lookup"]
    assert [t.name for t in model.requests[0].tools] == ["lookup", "final_result"]


def test_other_calls_in_the_same_reply_as_a_right_answer_are_not_run():
    ran = []

    @function_tool
    def note(text: str) -> str:
        """Write a note."""
        ran.append(text)
        return "ok"

    a, _ = agent([tool_call_response(("note", {"text": "x"}), ("final_result", GOOD))], tools=[note])
    result = a.run_sync("go", output=Invoice)
    assert result.output == GOOD and ran == []
    closing = result.messages[-1].content
    assert [p.content.split(":")[0] for p in closing] == ["Not run", "Received"]


def test_a_text_answer_in_tool_mode_is_taken_if_it_fits_else_the_tool_is_asked_for():
    a, _ = agent([text_response(f"Here: ```json\n{json.dumps(GOOD)}\n```")])
    assert a.run_sync("x", output=Invoice).output == GOOD
    a, model = agent([text_response("It is invoice A-1 for 12.5 euros."), tool_call_response(("final_result", GOOD))])
    result = a.run_sync("x", output=Invoice)
    assert result.output == GOOD and model.requests[1].tool_choice == "final_result"
    assert "calling the final_result tool" in model.requests[1].messages[-1].text
    (rejected,) = kinds(result, "output_rejected")
    assert rejected.source == "text" and rejected.errors[0] == "the final answer was text, not a call to final_result"


def test_a_tool_of_the_agent_with_the_output_tool_s_name_is_refused():
    @function_tool
    def final_result(x: str) -> str:
        """Clash."""
        return x

    with pytest.raises(ConfigError, match="output tool"):
        Agent(model="fake/x", providers=[FakeModel([])], tools=[final_result], output=Invoice)
    a, _ = agent([], tools=[final_result])
    with pytest.raises(ConfigError, match="output tool"):
        a.run_sync("x", output=Invoice)


# ---------------------------------------------------------------- text modes


def test_prompted_mode_asks_for_json_in_the_text_and_fixes_it_with_a_message():
    spec = OutputSpec.from_model(Invoice, mode="prompted")
    a, model = agent([text_response(json.dumps(WRONG)), text_response(json.dumps(GOOD))])
    result = a.run_sync("x", output=spec)
    assert result.output == GOOD and result.text == json.dumps(GOOD)
    first = model.requests[0]
    assert first.tools == () and first.response_format is None and "JSON Schema" in first.system[-1].text
    fix = model.requests[1].messages[-1].text
    assert "does not fit the required JSON Schema" in fix and "$.currency" in fix and model.requests[1].tool_choice is None


def test_native_mode_also_sends_the_provider_s_json_schema_mode():
    a, model = agent([text_response(json.dumps(GOOD))])
    result = a.run_sync("x", output=OutputSpec.from_model(Invoice, mode="native"))
    assert result.output == GOOD and model.requests[0].response_format == {"name": "final_result", "schema": Invoice.model_json_schema()}


def test_text_without_json_is_sent_back_with_why():
    a, model = agent([text_response("no idea"), text_response(json.dumps(GOOD))])
    result = a.run_sync("x", output=OutputSpec.from_model(Invoice, mode="prompted"))
    assert result.output == GOOD and "no JSON could be read" in kinds(result, "output_rejected")[0].errors[0]


def test_a_json_schema_dict_works_like_a_model():
    schema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer", "minimum": 1}}}
    a, _ = agent([tool_call_response(("final_result", {"n": 0})), tool_call_response(("final_result", {"n": 2}))])
    result = a.run_sync("x", output=schema)
    assert result.output == {"n": 2} and kinds(result, "output_rejected")[0].errors == ("$.n: must be at least 1, got 0",)


def test_a_shape_that_is_not_an_object_is_wrapped_for_the_tool_and_unwrapped_after():
    a, model = agent([tool_call_response(("final_result", {"result": [3, 1, 2]}))])
    result = a.run_sync("x", output=list[int])
    assert result.output == [3, 1, 2] and model.requests[0].tools[0].input_schema["required"] == ["result"]


# ---------------------------------------------------------------- the rest stays the same


def test_without_output_the_request_and_the_result_are_as_before():
    a, model = agent([text_response("hello")])
    result = a.run_sync("hi")
    request = model.requests[0]
    assert request.tools == () and request.tool_choice is None and request.response_format is None and request.system == ()
    assert result.output is None and result.stop == "completed" and result.text == "hello"


def test_the_agent_s_own_output_is_the_default_and_a_run_can_override_it():
    a, _ = agent([tool_call_response(("final_result", GOOD)), tool_call_response(("final_result", {"n": 1}))],
                 output=OutputConfig(json_schema=Invoice.model_json_schema()))
    assert a.run_sync("x").output == GOOD
    assert a.run_sync("y", output={"type": "object"}).output == {"n": 1}


def test_the_budget_still_caps_the_fixing():
    a, _ = agent([tool_call_response(("final_result", WRONG))] * 5, budget=Budget(max_steps=2))
    result = a.run_sync("x", output=OutputSpec.from_model(Invoice, max_retries=5))
    assert result.stop == "budget" and result.steps == 2 and len(kinds(result, "output_rejected")) == 2


def test_a_session_keeps_a_transcript_that_can_carry_on():
    sessions = InMemorySessionStore()
    a, model = agent([tool_call_response(("final_result", GOOD)), text_response("sure")], session_store=sessions)
    a.run_sync("extract", session="s1", output=Invoice)
    assert a.run_sync("thanks", session="s1").text == "sure"
    roles = [m.role for m in model.requests[1].messages]
    assert roles == ["user", "assistant", "user", "user"], "the output call has its result before the next turn"


def test_a_durable_run_with_output_ends_and_its_checkpoint_says_invalid_output_when_it_never_fits():
    store = InMemoryRunStore()
    a, _ = agent([tool_call_response(("final_result", WRONG))] * 2, run_store=store)
    result = a.run_sync("x", output=OutputSpec.from_model(Invoice, max_retries=1))
    assert result.stop == "invalid_output"
    import asyncio
    (checkpoint,) = asyncio.run(a.runs())
    assert checkpoint.status == "finished" and checkpoint.stop == "invalid_output"
