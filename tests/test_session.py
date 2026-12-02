"""Session stores: one shared set of checks for both stores, the file store's care with files, and the repair of half-done turns."""
import asyncio
import os

import pytest

from aisdk.adapters.filesession import FileSessionStore
from aisdk.contract import Message, TextPart, ToolCallPart, ToolResultPart
from aisdk.contract.errors import ConfigError
from aisdk.core.session import INTERRUPTED, InMemorySessionStore, repair_messages
from aisdk.ports.session import SessionConflict, SessionStore, check_session_id
from aisdk.testkit import FakeClock


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(params=["memory", "file"])
def store(request, tmp_path):
    clock = FakeClock(start=1000.0)
    if request.param == "memory":
        return InMemorySessionStore(clock)
    return FileSessionStore(tmp_path / "sessions", clock)


def conversation(n=1):
    messages = []
    for i in range(n):
        messages += [Message.user(f"question {i} — héllo"),
                     Message(role="assistant", content=(TextPart(text="calling"),
                                                        ToolCallPart(id=f"c{i}", name="add", arguments={"a": i, "b": 2}))),
                     Message(role="user", content=(ToolResultPart(call_id=f"c{i}", content=str(i + 2)),)),
                     Message.assistant(f"answer {i}")]
    return messages


# --- the checks both stores must pass ----------------------------------------------------------------------------------
def test_a_store_is_a_session_store(store):
    assert isinstance(store, SessionStore)


def test_saving_then_loading_gives_back_the_same_messages_and_a_new_session_starts_at_version_1(store):
    messages = conversation(2)
    assert run(store.load("alpha")) is None
    assert run(store.save("alpha", messages, None)) == 1
    loaded = run(store.load("alpha"))
    assert loaded.session_id == "alpha" and loaded.version == 1 and loaded.updated_at == 1000.0
    assert list(loaded.messages) == messages


def test_each_save_goes_up_one_version_and_replaces_the_messages(store):
    run(store.save("s", conversation(1), None))
    assert run(store.save("s", conversation(2), 1)) == 2
    assert run(store.save("s", conversation(3), 2)) == 3
    assert len(run(store.load("s")).messages) == 12


def test_a_save_based_on_an_old_version_or_on_nothing_is_refused_and_writes_nothing(store):
    run(store.save("s", conversation(1), None))
    run(store.save("s", conversation(2), 1))
    for stale in (None, 1, 5):
        with pytest.raises(SessionConflict, match="saved by someone else"):
            run(store.save("s", [Message.user("lost")], stale))
    loaded = run(store.load("s"))
    assert loaded.version == 2 and len(loaded.messages) == 8
    with pytest.raises(SessionConflict):
        run(store.save("never-saved", [Message.user("x")], 3))
    assert run(store.load("never-saved")) is None


def test_two_writers_who_read_the_same_version_cannot_both_save(store):
    run(store.save("s", [Message.user("one")], None))
    first = run(store.save("s", [Message.user("one"), Message.assistant("a")], 1))
    with pytest.raises(SessionConflict):
        run(store.save("s", [Message.user("one"), Message.assistant("b")], 1))
    assert first == 2 and run(store.load("s")).messages[-1].text == "a"


def test_list_gives_sorted_ids_and_delete_removes_one(store):
    for name in ["b", "a", "c.1"]:
        run(store.save(name, [Message.user(name)], None))
    assert run(store.list()) == ["a", "b", "c.1"]
    assert run(store.delete("b")) is True and run(store.delete("b")) is False
    assert run(store.list()) == ["a", "c.1"] and run(store.load("b")) is None
    assert run(store.save("b", [Message.user("again")], None)) == 1, "a deleted session starts again at 1"


@pytest.mark.parametrize("bad", ["", "a/b", "../x", "..", "a..b", ".hidden", "-x", "a b", "/etc/passwd", "x" * 129,
                                 "a\\b", "a\x00b", "é"])
def test_a_session_id_that_could_leave_the_folder_is_refused_by_every_method(store, bad):
    with pytest.raises(ConfigError, match="not allowed"):
        check_session_id(bad)
    for call in (lambda: store.load(bad), lambda: store.save(bad, [], None), lambda: store.delete(bad)):
        with pytest.raises(ConfigError, match="not allowed"):
            run(call())


def test_ids_with_dots_dashes_and_underscores_are_fine():
    for ok in ["a", "A1", "user_42-chat.v2", "x" * 128]:
        assert check_session_id(ok) == ok


# --- the file store ---------------------------------------------------------------------------------------------------
def test_the_file_store_makes_its_folder_on_the_first_save_and_writes_readable_json(tmp_path):
    folder = tmp_path / "deep" / "sessions"
    store = FileSessionStore(folder)
    assert run(store.list()) == [] and run(store.load("x")) is None and not folder.exists()
    run(store.save("x", [Message.user("héllo ✓")], None))
    text = (folder / "x.json").read_text(encoding="utf-8")
    assert "héllo ✓" in text and '"version": 1' in text


def test_a_failure_while_writing_leaves_the_old_session_whole_and_no_temporary_file_behind(tmp_path, monkeypatch):
    folder = tmp_path / "s"
    store = FileSessionStore(folder)
    run(store.save("x", [Message.user("old")], None))

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError, match="disk full"):
        run(store.save("x", [Message.user("new")], 1))
    monkeypatch.undo()
    assert run(store.load("x")).messages[0].text == "old" and run(store.load("x")).version == 1
    assert sorted(p.name for p in folder.iterdir()) == ["x.json"]


def test_a_failure_before_the_rename_is_the_same_as_a_crash_the_old_file_is_intact(tmp_path, monkeypatch):
    store = FileSessionStore(tmp_path)
    run(store.save("x", [Message.user("old")], None))
    monkeypatch.setattr(os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("io error")))
    with pytest.raises(OSError):
        run(store.save("x", [Message.user("new")], 1))
    monkeypatch.undo()
    assert run(store.load("x")).messages[0].text == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_a_stray_temporary_file_from_a_crash_is_not_listed_and_does_not_block_saves(tmp_path):
    store = FileSessionStore(tmp_path)
    (tmp_path / ".tmp-abc123.json").write_text("half a fi", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "bad name.json").write_text("{}", encoding="utf-8")
    run(store.save("real", [Message.user("x")], None))
    assert run(store.list()) == ["real"]


def test_a_damaged_session_file_is_a_clear_error_naming_the_file_not_a_crash(tmp_path):
    store = FileSessionStore(tmp_path)
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "wrong.json").write_text('{"session_id": "wrong"}', encoding="utf-8")
    for name in ("broken", "wrong"):
        with pytest.raises(ConfigError, match=rf"session file .*{name}\.json is not a valid session"):
            run(store.load(name))


def test_a_session_survives_a_new_store_object_on_the_same_folder(tmp_path):
    run(FileSessionStore(tmp_path).save("keep", conversation(1), None))
    again = FileSessionStore(tmp_path)
    assert list(run(again.load("keep")).messages) == conversation(1)
    assert run(again.save("keep", conversation(2), 1)) == 2


def test_saves_from_many_tasks_at_once_are_serialised_so_exactly_one_wins_each_version(tmp_path):
    store = FileSessionStore(tmp_path)
    run(store.save("s", [Message.user("start")], None))

    async def race():
        results = await asyncio.gather(*(store.save("s", [Message.user(str(i))], 1) for i in range(6)),
                                       return_exceptions=True)
        return results

    results = run(race())
    assert sum(1 for r in results if r == 2) == 1
    assert sum(1 for r in results if isinstance(r, SessionConflict)) == 5


# --- repair -----------------------------------------------------------------------------------------------------------
def calls(*ids):
    return Message(role="assistant", content=tuple(ToolCallPart(id=i, name="t", arguments={}) for i in ids))


def results(*ids):
    return Message(role="user", content=tuple(ToolResultPart(call_id=i, content="ok") for i in ids))


def test_a_whole_conversation_is_returned_unchanged():
    messages = conversation(3)
    repaired, closed = repair_messages(messages)
    assert (list(repaired), closed) == (messages, 0)
    assert repair_messages([]) == ((), 0)


def test_calls_with_no_result_at_the_end_get_error_results_in_the_order_of_the_calls():
    repaired, closed = repair_messages([Message.user("go"), calls("a", "b")])
    assert closed == 2 and len(repaired) == 3 and repaired[2].role == "user"
    assert [(p.call_id, p.is_error, p.content) for p in repaired[2].content] == [
        ("a", True, INTERRUPTED), ("b", True, INTERRUPTED)]


def test_a_call_missing_from_a_message_of_results_is_added_to_that_message():
    repaired, closed = repair_messages([Message.user("go"), calls("a", "b"), results("a")])
    assert closed == 1 and len(repaired) == 3
    assert [(p.call_id, p.is_error) for p in repaired[2].content] == [("a", False), ("b", True)]


def test_a_turn_that_was_cut_and_followed_by_a_new_question_gets_its_results_in_between():
    repaired, closed = repair_messages([Message.user("go"), calls("a"), Message.user("never mind, new question")])
    assert closed == 1 and [m.role for m in repaired] == ["user", "assistant", "user", "user"]
    assert repaired[2].content[0].call_id == "a" and repaired[3].text == "never mind, new question"


def test_repairing_twice_changes_nothing_more_and_the_input_is_not_modified():
    original = [Message.user("go"), calls("a", "b")]
    once, first = repair_messages(original)
    twice, second = repair_messages(once)
    assert (first, second) == (2, 0) and twice == once and len(original) == 2
