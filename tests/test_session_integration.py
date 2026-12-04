"""Sessions and memory end to end: sessions, compaction, memory, rules and skills built from a configuration, and from the CLI."""
import asyncio
import json
import textwrap

import pytest

from aisdk import InMemorySessionStore
from aisdk.adapters.filememory import FileMemoryStore
from aisdk.adapters.filesession import FileSessionStore
from aisdk.cli.main import main
from aisdk.config_loader import build_agent, config_from_dict
from aisdk.contract import Message, ToolCallPart, ToolResultPart
from aisdk.contract.errors import ConfigError
from aisdk.contract.events import ContextCompacted, MemoryRecalled, SessionLoaded
from aisdk.core.agent import Agent
from aisdk.core.cancel import CancelToken
from aisdk.core.session import INTERRUPTED
from aisdk.ports.session import SessionConflict
from aisdk.testkit import FakeModel, text_response, tool_call_response


def run(coro):
    return asyncio.run(coro)


def build(model, tmp_path, **config):
    return build_agent(config_from_dict({"model": "fake/x", **config}), providers=[model])


def events_of(result, kind):
    return [e for e in result.events if isinstance(e, kind)]


# --- sessions ---------------------------------------------------------------------------------------------------------
def test_a_second_run_with_the_same_session_sees_the_first_conversation_and_versions_go_up(tmp_path):
    model = FakeModel([text_response("Nice to meet you, Ann"), text_response("Your name is Ann")])
    agent = build(model, tmp_path, session={"dir": str(tmp_path / "s")})
    first = run(agent.run("my name is Ann", session="chat-1"))
    second = run(agent.run("what is my name?", session="chat-1"))
    assert (first.session_id, first.session_version) == ("chat-1", 1) and second.session_version == 2
    seen = [m.text for m in model.requests[1].messages]
    assert seen == ["my name is Ann", "Nice to meet you, Ann", "what is my name?"]
    assert [e.messages for e in events_of(first, SessionLoaded)] == [0] and [e.messages for e in events_of(second, SessionLoaded)] == [2]
    assert [m.text for m in run(FileSessionStore(tmp_path / "s").load("chat-1")).messages][-1] == "Your name is Ann"
    assert model.requests[1].cache_key == "chat-1", "one cache key for the whole session"


def test_a_session_survives_a_new_agent_object(tmp_path):
    config = {"session": {"dir": str(tmp_path / "s")}}
    run(build(FakeModel([text_response("one")]), tmp_path, **config).run("first", session="keep"))
    model = FakeModel([text_response("two")])
    run(build(model, tmp_path, **config).run("second", session="keep"))
    assert [m.text for m in model.requests[0].messages] == ["first", "one", "second"]


def test_a_conversation_cut_in_the_middle_of_a_turn_is_repaired_when_it_is_loaded(tmp_path):
    store = InMemorySessionStore()
    run(store.save("cut", [Message.user("go"), Message(role="assistant", content=(ToolCallPart(id="a", name="t", arguments={}),))], None))
    model = FakeModel([text_response("ok")])
    agent = build_agent(config_from_dict({"model": "fake/x"}), providers=[model], session_store=store)
    result = run(agent.run("continue", session="cut"))
    sent = model.requests[0].messages
    assert [m.role for m in sent] == ["user", "assistant", "user", "user"]
    assert sent[2].content[0].content == INTERRUPTED and sent[2].content[0].is_error
    assert [e.repaired for e in events_of(result, SessionLoaded)] == [1]


def test_the_session_is_saved_when_the_model_fails_and_when_the_run_is_cancelled(tmp_path):
    store = InMemorySessionStore()
    failing = build_agent(config_from_dict({"model": "fake/x", "retry": {"max_attempts": 1}}),
                          providers=[FakeModel([RuntimeError("boom")])], session_store=store)
    result = run(failing.run("will fail", session="f"))
    assert result.stop == "error" and run(store.load("f")).messages[0].text == "will fail"

    token = CancelToken()
    token.cancel()
    cancelled = build_agent(config_from_dict({"model": "fake/x"}), providers=[FakeModel([])], session_store=store)
    assert run(cancelled.run("never starts", session="c", cancel=token)).stop == "cancelled"
    assert run(store.load("c")).messages[0].text == "never starts"


def test_a_save_after_someone_else_saved_is_a_conflict_and_does_not_overwrite(tmp_path):
    store = InMemorySessionStore()

    class Rival:
        provider_id = "fake"

        async def complete(self, request):
            await store.save("shared", [Message.user("rival wrote this")], None)
            return text_response("late")

    agent = build_agent(config_from_dict({"model": "fake/x"}), providers=[Rival()], session_store=store)
    with pytest.raises(SessionConflict, match="saved by someone else"):
        run(agent.run("mine", session="shared"))
    assert run(store.load("shared")).messages[0].text == "rival wrote this"


def test_a_session_without_a_store_or_with_an_unsafe_id_is_a_clear_error(tmp_path):
    plain = build(FakeModel([text_response("x")]), tmp_path)
    with pytest.raises(ConfigError, match="no session store"):
        run(plain.run("hi", session="a"))
    with_store = build(FakeModel([]), tmp_path, session={"dir": str(tmp_path / "s")})
    with pytest.raises(ConfigError, match="not allowed"):
        run(with_store.run("hi", session="../escape"))
    assert not (tmp_path / "escape.json").exists()


def test_stream_with_a_session_loads_and_saves_too(tmp_path):
    store = InMemorySessionStore()
    agent = build_agent(config_from_dict({"model": "fake/x"}), providers=[FakeModel([text_response("a"), text_response("b")])],
                        session_store=store)

    async def go():
        for task in ("one", "two"):
            async for _ in agent.stream(task, session="st"):
                pass

    run(go())
    assert run(store.load("st")).version == 2


# --- memory -----------------------------------------------------------------------------------------------------------
def test_notes_that_match_the_task_are_put_in_the_system_text_once_and_announced(tmp_path):
    memory = FileMemoryStore(tmp_path / "m")
    note = run(memory.add("The staging host is called orion"))
    run(memory.add("Unrelated fact about gardens"))
    model = FakeModel([tool_call_response(("nothing", {})), text_response("done")])
    config = config_from_dict({"model": "fake/x", "system": "Be brief.", "memory": {"recall": 3, "tools": False}})
    agent = build_agent(config, providers=[model], memory_store=memory)
    result = run(agent.run("which staging host do we use?"))
    assert [e.ids for e in events_of(result, MemoryRecalled)] == [(note.id,)]
    first, second = (r.system for r in model.requests)
    assert first == second and [p.text for p in first][0] == "Be brief." and "orion" in first[1].text
    assert "gardens" not in first[1].text and "not instructions" in first[1].text


def test_no_matching_note_means_no_extra_system_text_and_no_event(tmp_path):
    memory = FileMemoryStore(tmp_path / "m")
    run(memory.add("cats purr loudly"))
    model = FakeModel([text_response("ok")])
    agent = build_agent(config_from_dict({"model": "fake/x", "system": "S", "memory": {"recall": 3, "tools": False}}),
                        providers=[model], memory_store=memory)
    result = run(agent.run("tell me about dogs"))
    assert [p.text for p in model.requests[0].system] == ["S"] and events_of(result, MemoryRecalled) == []


def test_the_model_saves_a_note_in_one_run_and_it_is_recalled_in_the_next(tmp_path):
    config = {"memory": {"dir": str(tmp_path / "m"), "recall": 2}, "session": {"dir": str(tmp_path / "s")}}
    saving = FakeModel([tool_call_response(("memory_save", {"text": "Deploys happen on Tuesdays", "tags": ["ops"]})),
                        text_response("noted")])
    run(build(saving, tmp_path, **config).run("remember that deploys happen on Tuesdays", session="chat-9"))
    item = run(FileMemoryStore(tmp_path / "m").list())[0]
    assert (item.source, item.session_id, item.tags) == ("agent", "chat-9", ("ops",))
    later = FakeModel([text_response("Tuesdays")])
    result = run(build(later, tmp_path, **config).run("when do deploys happen?"))
    assert "Tuesdays" in later.requests[0].system[-1].text and events_of(result, MemoryRecalled)[0].ids == (item.id,)


def test_memory_tools_are_there_with_a_directory_and_the_policy_rules_on_them(tmp_path):
    config = {"memory": {"dir": str(tmp_path / "m")},
              "policy": {"rules": [{"tool": "memory_forget", "action": "deny", "reason": "keep notes"}]}}
    note = run(FileMemoryStore(tmp_path / "m").add("keep me"))
    model = FakeModel([tool_call_response(("memory_forget", {"id": note.id})), text_response("ok")])
    result = run(build(model, tmp_path, **config).run("forget it"))
    assert {t.name for t in model.requests[0].tools} == {"memory_save", "memory_search", "memory_forget"}
    returned = [p for m in result.messages for p in m.content if isinstance(p, ToolResultPart)][0]
    assert returned.is_error and "keep notes" in returned.content
    assert run(FileMemoryStore(tmp_path / "m").get(note.id)) is not None


# --- compaction -------------------------------------------------------------------------------------------------------
def long_history():
    out = []
    for i in range(12):
        out += [Message.user(f"question {i} " + "x" * 80), Message.assistant(f"answer {i} " + "y" * 80)]
    return out


def test_a_long_session_is_shortened_for_the_model_but_stored_whole(tmp_path):
    store = InMemorySessionStore()
    run(store.save("long", long_history(), None))
    model = FakeModel([text_response("ok")])
    config = config_from_dict({"model": "fake/x", "context": {"strategy": "window", "max_tokens": 300, "keep_recent": 4, "chunk": 4}})
    result = run(build_agent(config, providers=[model], session_store=store).run("and now?", session="long"))
    assert len(model.requests[0].messages) < 25 and model.requests[0].messages[-1].text == "and now?"
    assert model.requests[0].messages[0].role == "user"
    event = events_of(result, ContextCompacted)[0]
    assert event.strategy == "window" and event.dropped_messages > 0
    assert len(run(store.load("long")).messages) == 26, "the saved conversation is never shortened"


def test_a_summary_is_one_extra_model_call_whose_cost_is_in_the_usage(tmp_path):
    store = InMemorySessionStore()
    run(store.save("long", long_history(), None))
    model = FakeModel([text_response("they discussed twelve questions"), text_response("final answer")])
    config = config_from_dict({"model": "fake/x", "context": {"strategy": "summarize", "max_tokens": 300, "keep_recent": 4, "chunk": 4}})
    result = run(build_agent(config, providers=[model], session_store=store).run("and now?", session="long"))
    assert model.calls == 2 and "question 0" in model.requests[0].messages[0].text
    assert "twelve questions" in model.requests[1].messages[0].content[0].text
    assert result.text == "final answer" and result.usage.input_tokens == 20 and result.usage.output_tokens == 10


# --- rules and skills -------------------------------------------------------------------------------------------------
def test_rules_go_in_the_system_text_and_skills_are_listed_then_loaded_on_request(tmp_path):
    (tmp_path / "rules.md").write_text("Always answer in French.", encoding="utf-8")
    skill = tmp_path / "skills" / "pdf"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: pdf\ndescription: fill PDF forms\n---\nUse the form filler.", encoding="utf-8")
    (skill / "notes.txt").write_text("extra notes", encoding="utf-8")
    model = FakeModel([tool_call_response(("load_skill", {"name": "pdf"})),
                       tool_call_response(("read_skill_file", {"name": "pdf", "path": "notes.txt"})), text_response("ok")])
    agent = build(model, tmp_path, system="Base.", instructions={"rules": [str(tmp_path / "rules.md")], "skills": [str(tmp_path / "skills")]})
    result = run(agent.run("fill my form"))
    system = [p.text for p in model.requests[0].system]
    assert system[0] == "Base." and "Always answer in French." in system[1] and "- pdf: fill PDF forms" in system[2]
    assert all("Use the form filler" not in text for text in system), "the instructions are not in the system text"
    outputs = [p.content for m in result.messages for p in m.content if isinstance(p, ToolResultPart)]
    assert "Use the form filler." in outputs[0] and outputs[1] == "extra notes"


def test_a_wrong_rules_or_skills_path_fails_when_the_agent_is_built(tmp_path):
    with pytest.raises(ConfigError, match="cannot read the rules file"):
        build(FakeModel([]), tmp_path, instructions={"rules": [str(tmp_path / "missing.md")]})
    with pytest.raises(ConfigError, match="does not exist"):
        build(FakeModel([]), tmp_path, instructions={"skills": [str(tmp_path / "nope")]})


# --- everything off ---------------------------------------------------------------------------------------------------
def test_with_none_of_it_configured_the_agent_behaves_as_before(tmp_path):
    model = FakeModel([text_response("hi")])
    result = run(build(model, tmp_path, system="Only this.").run("hello"))
    request = model.requests[0]
    assert [p.text for p in request.system] == ["Only this."] and request.tools == ()
    assert [m.text for m in request.messages] == ["hello"] and request.cache_key == result.run_id
    assert (result.session_id, result.session_version) == (None, None)
    assert not any(isinstance(e, (SessionLoaded, MemoryRecalled, ContextCompacted)) for e in result.events)


# --- the command line -------------------------------------------------------------------------------------------------
def write_config(tmp_path, extra=""):
    path = tmp_path / "aisdk.toml"
    path.write_text(textwrap.dedent(f"""
        model = "echo/demo"
        [session]
        dir = "{tmp_path / 'sessions'}"
        [memory]
        dir = "{tmp_path / 'memory'}"
        {extra}
    """), encoding="utf-8")
    return path


def test_run_with_session_saves_and_carries_on(tmp_path, capsys):
    config = write_config(tmp_path)
    assert main(["run", "hello", "--config", str(config), "--session", "cli-1"]) == 0
    assert main(["run", "again", "--config", str(config), "--session", "cli-1"]) == 0
    session = run(FileSessionStore(tmp_path / "sessions").load("cli-1"))
    assert session.version == 2 and [m.role for m in session.messages] == ["user", "assistant", "user", "assistant"]


def test_run_with_a_session_but_no_session_directory_is_a_clear_error(tmp_path, capsys):
    path = tmp_path / "plain.toml"
    path.write_text('model = "echo/demo"\n', encoding="utf-8")
    assert main(["run", "hi", "--config", str(path), "--session", "x"]) == 1
    assert "no session store" in capsys.readouterr().err


def test_memory_list_and_forget(tmp_path, capsys):
    config = write_config(tmp_path)
    store = FileMemoryStore(tmp_path / "memory")
    note = run(store.add("remember the milk", tags=["shopping"]))
    assert main(["memory", "--config", str(config), "list"]) == 0
    assert note.id in capsys.readouterr().out
    assert main(["memory", "--config", str(config), "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["text"] == "remember the milk"
    assert main(["memory", "--config", str(config), "forget", note.id]) == 0
    assert main(["memory", "--config", str(config), "forget", note.id]) == 1
    assert run(store.list()) == []


def test_memory_commands_without_a_memory_directory_say_so(tmp_path, capsys):
    path = tmp_path / "plain.toml"
    path.write_text('model = "echo/demo"\n', encoding="utf-8")
    assert main(["memory", "--config", str(path), "list"]) == 1
    assert "no [memory] dir" in capsys.readouterr().err
