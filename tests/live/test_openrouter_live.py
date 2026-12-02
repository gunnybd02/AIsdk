"""Real calls to a real model through OpenRouter. Conditions are loose on purpose: a model's wording changes from run to run, so
a test checks what must hold (a tool really ran, a file really changed, the pinned host really answered, the reasoning really came
back), not the exact words."""
import asyncio

import pytest

from aisdk.config_loader import build_agent, config_from_dict
from aisdk.contract import Message
from aisdk.contract.events import ContextCompacted, TextDelta, ToolReturned
from aisdk.core.session import InMemorySessionStore
from aisdk.testkit.mock_tools import MockWorkspace, claude_like_tools
from conftest import HOSTS, MODEL

pytestmark = pytest.mark.live


def run(coro):
    return asyncio.run(coro)


def agent(host=None, tools=(), reasoning=False, **config):
    options = {}
    if host:
        options.update(only=[HOSTS[host]], allow_fallbacks=False)
    if reasoning:
        options["reasoning"] = True
    base = {"model": MODEL, "max_tokens": 1500, "budget": {"max_steps": 8}, "provider_options": {"openrouter": options}}
    return build_agent(config_from_dict({**base, **config}), tools=list(tools))


def served_by(result):
    return [m.extra["served_by"] for m in result.messages if m.role == "assistant" and "served_by" in m.extra]


def cost(result):
    return None if result.usage.cost_usd is None else round(result.usage.cost_usd, 6)


# --- the basics -------------------------------------------------------------------------------------------------------
def test_a_plain_question_gets_an_answer_with_usage_cost_and_the_host_that_served_it(net, report):
    result = run(agent("sail").run("Reply with exactly one word: pong"))
    assert result.stop == "completed" and "pong" in result.text.lower()
    assert result.usage.input_tokens > 0 and result.usage.output_tokens > 0
    assert result.usage.cost_usd is not None and result.usage.cost_usd > 0, "OpenRouter reports the cost of the call"
    assert served_by(result) and "sail" in served_by(result)[0].lower()
    body = net.bodies[0]
    assert body["provider"] == {"only": [HOSTS["sail"]], "allow_fallbacks": False} and body["usage"] == {"include": True}
    report(host=served_by(result), tokens=f"{result.usage.input_tokens}/{result.usage.output_tokens}", cost=cost(result))


def test_the_model_calls_a_tool_reads_its_result_and_answers_with_it(net, report):
    workspace = MockWorkspace()
    result = run(agent("sail", claude_like_tools(workspace)).run(
        "What is the weather in Hanoi? Use the get_weather tool, then tell me what it said."))
    assert result.stop == "completed"
    returned = [e for e in result.events if isinstance(e, ToolReturned)]
    assert any(e.name == "get_weather" and not e.is_error for e in returned)
    assert "hanoi" in result.text.lower() and result.steps >= 2
    report(steps=result.steps, tools=[e.name for e in returned], cost=cost(result))


def test_a_coding_style_task_reads_edits_and_checks_a_file_with_the_mock_tools(net, report):
    workspace = MockWorkspace({"README.md": "# Demo\nhello world\n", "notes/todo.txt": "buy milk\n"})
    result = run(agent("sail", claude_like_tools(workspace)).run(
        "In README.md change the word 'hello' to 'goodbye'. Read the file first, use edit_file, then run `cat README.md` "
        "with bash to check it, and tell me the final content."))
    names = [name for name, _ in workspace.calls]
    assert "goodbye" in workspace.files["README.md"] and "hello" not in workspace.files["README.md"]
    assert "read_file" in names and "edit_file" in names
    assert workspace.files["notes/todo.txt"] == "buy milk\n", "nothing else was touched"
    report(calls=names, steps=result.steps, stop=result.stop, cost=cost(result))


def test_a_tool_that_fails_is_read_by_the_model_which_then_recovers(net, report):
    workspace = MockWorkspace({"data/real.txt": "the answer is 42\n"})
    result = run(agent("sail", claude_like_tools(workspace)).run(
        "Read the file data/missing.txt. If it does not exist, list the data directory and read the file that is there, "
        "then tell me the answer it holds."))
    errors = [e for e in result.events if isinstance(e, ToolReturned) and e.is_error]
    assert errors, "the first read must have failed"
    assert "42" in result.text
    report(errors=len(errors), steps=result.steps, cost=cost(result))


# --- reasoning and the host -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("host", ["sail", "deepinfra"])
def test_reasoning_comes_back_unchanged_in_the_second_turn_and_the_same_host_answers_both(net, report, host):
    sessions = InMemorySessionStore()
    a = build_with_sessions(host, sessions)
    first = run(a.run("How many r's are in the word 'strawberry'?", session="r"))
    second = run(a.run("Are you sure? Think carefully.", session="r"))
    assert first.stop == second.stop == "completed" and "3" in first.text
    details = first.messages[-1].extra.get("reasoning_details")
    report(host=served_by(first) + served_by(second), reasoning_details=bool(details), first_cost=cost(first),
           second_cost=cost(second), second_cached=second.usage.cache_read_tokens)
    hosts = [h.lower() for h in served_by(first) + served_by(second)[-1:]]  # the second result repeats the first answer's host
    assert len(hosts) == 2 and len(set(hosts)) == 1 and host in hosts[0].replace(" ", ""), "pinned: the same host both times"
    if details:  # not every host returns reasoning_details; when it does it must go back untouched
        sent = [m for m in net.bodies[1]["messages"] if m["role"] == "assistant"][0]
        assert sent["reasoning_details"] == details


def build_with_sessions(host, sessions):
    options = {"only": [HOSTS[host]], "allow_fallbacks": False, "reasoning": True}
    config = config_from_dict({"model": MODEL, "max_tokens": 1500, "provider_options": {"openrouter": options}})
    return build_agent(config, session_store=sessions)


LONG_SYSTEM = ("You are a meticulous assistant for a logistics company. Reference notes follow; answer briefly.\n" +
               "\n".join(f"Note {i}: warehouse {i % 7} ships {100 + i} pallets on day {i % 28 + 1} of the month, "
                         f"route code R{i:03d}, carrier C{i % 5}, dock {i % 9}." for i in range(1, 160)))


@pytest.mark.parametrize("host", ["sail", "deepinfra"])
def test_the_same_long_prompt_twice_on_a_pinned_host_shows_what_that_host_caches(net, report, host):
    a = agent(host, system=LONG_SYSTEM)
    rows = []
    for question in ("Which carrier handles route code R007? One word.", "Which carrier handles route code R008? One word."):
        result = run(a.run(question))
        rows.append((result.usage.input_tokens, result.usage.cache_read_tokens, cost(result), served_by(result)))
    report(host=host, calls=rows)
    assert all(row[3] and host in row[3][0].lower().replace(" ", "") for row in rows), "every call was served by the pinned host"
    assert rows[0][0] > 1000, "the prompt is long enough for a cache to matter"
    assert rows[1][1] >= rows[0][1], "a second call never reads less from the cache than the first"


def test_without_a_pin_the_host_may_change_between_calls_which_is_why_pinning_exists(net, report):
    a = agent(None, system=LONG_SYSTEM)
    hosts, cached = [], []
    for i in range(3):
        result = run(a.run(f"Which carrier handles route code R00{i + 1}? One word."))
        hosts += served_by(result)
        cached.append(result.usage.cache_read_tokens)
    report(hosts=hosts, cache_read_per_call=cached, note="an unpinned run may hop between hosts and lose its cache")
    assert len(hosts) == 3 and all(hosts)


# --- the rest of the SDK, on a real model -----------------------------------------------------------------------------
def test_a_policy_that_denies_a_tool_stops_the_real_model_from_using_it(net, report):
    workspace = MockWorkspace({"a.txt": "keep"})
    policy = {"rules": [{"tool": "write_file", "action": "deny", "reason": "this agent may not write files"}]}
    result = run(agent("sail", claude_like_tools(workspace), policy=policy).run(
        "Create a file named b.txt containing the word hi using write_file. If you are not allowed, say so."))
    assert "b.txt" not in workspace.files and workspace.files == {"a.txt": "keep"}
    denied = [e for e in result.events if e.type == "policy_decided" and e.action == "deny"]
    assert denied and result.stop == "completed"
    report(denied=len(denied), answer=result.text[:80])


def test_a_durable_run_pauses_for_approval_ends_and_a_new_agent_resumes_it_with_the_real_model(net, report, tmp_path):
    workspace = MockWorkspace()
    config = {"durable": {"dir": str(tmp_path / "runs")},
              "policy": {"rules": [{"tool": "write_file", "action": "ask", "reason": "writes a file"}]}}
    paused = run(agent("sail", claude_like_tools(workspace), **config).run(
        "Write the text 'approved' to a file named out.txt using write_file, then tell me you did."))
    assert paused.stop == "paused" and workspace.files == {}
    call_id = paused.pending[0].call.id
    later = agent("sail", claude_like_tools(workspace), **config)
    done = run(later.resume(paused.run_id, decisions={call_id: True}))
    assert done.stop == "completed" and workspace.files.get("out.txt") == "approved"
    assert done.run_id == paused.run_id and done.steps >= 2
    report(paused_on=paused.pending[0].call.name, resumed_steps=done.steps, total_cost=cost(done))


def test_a_refusal_after_a_pause_is_read_by_the_model_and_the_tool_never_runs(net, report, tmp_path):
    workspace = MockWorkspace()
    config = {"durable": {"dir": str(tmp_path / "runs")},
              "policy": {"rules": [{"tool": "write_file", "action": "ask"}]}}
    paused = run(agent("sail", claude_like_tools(workspace), **config).run("Write 'x' to z.txt with write_file."))
    done = run(agent("sail", claude_like_tools(workspace), **config).resume(paused.run_id, decisions={paused.pending[0].call.id: False}))
    assert done.stop == "completed" and workspace.files == {}
    report(answer=done.text[:100])


def test_a_session_remembers_across_runs(net, report):
    sessions = InMemorySessionStore()
    a = build_agent(config_from_dict({"model": MODEL, "max_tokens": 400,
                                      "provider_options": {"openrouter": {"only": [HOSTS["sail"]], "allow_fallbacks": False}}}),
                    session_store=sessions)
    run(a.run("My name is Ana and I like green tea. Just say OK.", session="who"))
    second = run(a.run("What is my name and what do I like? Answer in one short sentence.", session="who"))
    assert "ana" in second.text.lower() and "tea" in second.text.lower() and second.session_version == 2
    report(answer=second.text[:100])


def test_a_long_history_is_summarized_for_the_model_and_the_stored_session_stays_whole(net, report):
    sessions = InMemorySessionStore()
    history = []
    for i in range(10):
        history += [Message.user(f"Fact {i}: the code word for project {i} is word{i}. " + "Remember it. " * 25),
                    Message.assistant(f"Noted fact {i}.")]
    run(sessions.save("long", history, None))
    config = {"context": {"strategy": "summarize", "max_tokens": 600, "keep_recent": 4, "chunk": 4}, "max_tokens": 500}
    a = build_agent(config_from_dict({"model": MODEL, **config,
                                      "provider_options": {"openrouter": {"only": [HOSTS["sail"]], "allow_fallbacks": False}}}),
                    session_store=sessions)
    result = run(a.run("What is the code word for project 0? One word.", session="long"))
    compacted = [e for e in result.events if isinstance(e, ContextCompacted)]
    assert compacted and compacted[0].summary_tokens > 0 and compacted[0].dropped_messages > 0
    assert len(run(sessions.load("long")).messages) == 22, "the saved conversation is never shortened"
    assert net.bodies[0]["messages"][0]["role"] == "user", "the summary request is its own call"
    report(dropped=compacted[0].dropped_messages, before=compacted[0].tokens_before, after=compacted[0].tokens_after,
           summary_tokens=compacted[0].summary_tokens, answer=result.text[:60], cost=cost(result))


def test_streaming_gives_text_pieces_that_add_up_to_the_answer_and_a_usage(net, report):
    result = run(agent("sail", stream=True).run("Write three short sentences about rain."))
    pieces = [e.text for e in result.events if isinstance(e, TextDelta)]
    assert len(pieces) >= 1 and "".join(pieces) == result.text and result.text.strip()
    assert result.usage.input_tokens > 0 and result.usage.output_tokens > 0
    report(pieces=len(pieces), cost=cost(result))


def test_a_streamed_tool_call_arrives_whole_and_runs(net, report):
    workspace = MockWorkspace()
    result = run(agent("sail", claude_like_tools(workspace), stream=True).run("Use the calculator tool to compute 123*456, then tell me the result."))
    assert any(isinstance(e, ToolReturned) and e.name == "calculator" and not e.is_error for e in result.events)
    assert "56088" in result.text.replace(",", "").replace(" ", "")
    report(steps=result.steps)


# --- failures are answers, not crashes --------------------------------------------------------------------------------
def test_a_pin_to_a_host_that_does_not_exist_ends_the_run_with_a_readable_error(net, report):
    options = {"only": ["no-such-host/fp0"], "allow_fallbacks": False}
    a = build_agent(config_from_dict({"model": MODEL, "retry": {"max_attempts": 1}, "provider_options": {"openrouter": options}}))
    result = run(a.run("hi"))
    assert result.stop == "error" and result.error
    report(error=result.error[:140])


def test_an_unknown_model_ends_the_run_with_a_readable_error(net, report):
    a = build_agent(config_from_dict({"model": "openrouter/no-such-vendor/no-such-model", "retry": {"max_attempts": 1}}))
    result = run(a.run("hi"))
    assert result.stop == "error" and "OpenRouter API" in result.error
    report(error=result.error[:140])
