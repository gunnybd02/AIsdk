"""Memory: both stores behave the same, notes expire, provenance is kept, the tools go through the policy, search ranks."""
import asyncio
import os

import pytest

from aisdk.adapters.filememory import FileMemoryStore
from aisdk.contract import ToolCallPart
from aisdk.contract.config import PolicyConfig, PolicyRule
from aisdk.contract.errors import ConfigError, ToolError
from aisdk.core.memory import MAX_TEXT, RECALL_HEADER, InMemoryMemoryStore, describe, memory_tools, recall
from aisdk.core.pipeline import compose
from aisdk.core.policy import policy_middleware
from aisdk.ports.memory import MemoryStore, rank, words
from aisdk.testkit import FakeClock


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(params=["memory", "file"])
def env(request, tmp_path):
    clock = FakeClock(start=1000.0)
    store = InMemoryMemoryStore(clock) if request.param == "memory" else FileMemoryStore(tmp_path / "mem", clock)
    return store, clock


# --- create, read, update, delete -------------------------------------------------------------------------------------
def test_a_store_is_a_memory_store(env):
    assert isinstance(env[0], MemoryStore)


def test_add_get_list_and_delete(env):
    store, clock = env
    a = run(store.add("The user prefers metric units", tags=["prefs"]))
    clock.advance(5)
    b = run(store.add("The deploy key lives in the vault"))
    assert a.id != b.id and a.created_at == a.updated_at == 1000.0 and b.created_at == 1005.0
    assert run(store.get(a.id)) == a and run(store.get("nope")) is None
    assert [i.id for i in run(store.list())] == [b.id, a.id], "newest first"
    assert [i.id for i in run(store.list(limit=1))] == [b.id]
    assert run(store.delete(a.id)) is True and run(store.delete(a.id)) is False
    assert run(store.get(a.id)) is None and [i.id for i in run(store.list())] == [b.id]


def test_provenance_is_kept_with_the_item(env):
    store, _ = env
    item = run(store.add("note", source="user", session_id="chat-1", tags=("t",)))
    again = run(store.get(item.id))
    assert (again.source, again.session_id, again.tags) == ("user", "chat-1", ("t",))
    assert run(store.add("other")).source == "agent"


# --- expiry -----------------------------------------------------------------------------------------------------------
def test_an_expired_item_is_not_found_listed_or_got(env):
    store, clock = env
    short = run(store.add("short lived coffee note", expires_at=1100.0))
    run(store.add("long lived coffee note"))
    assert len(run(store.search("coffee"))) == 2
    clock.advance(100)
    assert run(store.get(short.id)) is None
    assert [i.text for i in run(store.search("coffee"))] == ["long lived coffee note"]
    assert [i.text for i in run(store.list())] == ["long lived coffee note"]


def test_the_file_store_drops_expired_items_from_the_file_on_the_next_change(tmp_path):
    clock = FakeClock(start=1000.0)
    store = FileMemoryStore(tmp_path, clock)
    run(store.add("old", expires_at=1010.0))
    clock.advance(50)
    run(store.add("new"))
    assert "old" not in (tmp_path / "memory.json").read_text(encoding="utf-8")


# --- search ranking ---------------------------------------------------------------------------------------------------
def test_search_ranks_by_matching_words_then_newest_and_skips_non_matches(env):
    store, clock = env
    one = run(store.add("coffee is served at nine"))
    clock.advance(1)
    two = run(store.add("coffee and tea are served in the kitchen at nine"))
    clock.advance(1)
    three = run(store.add("coffee machine broke"))
    run(store.add("nothing relevant here"))
    found = run(store.search("coffee kitchen nine"))
    assert [i.id for i in found] == [two.id, one.id, three.id]
    assert [i.id for i in run(store.search("coffee", limit=2))] == [three.id, two.id], "equal scores: newest first"
    assert run(store.search("zebra")) == [] and run(store.search("")) == [] and run(store.search("coffee", limit=0)) == []


def test_search_can_require_tags_and_matches_tag_words(env):
    store, _ = env
    a = run(store.add("alpha fact", tags=["project-x"]))
    run(store.add("alpha fact too", tags=["other"]))
    assert [i.id for i in run(store.search("alpha", tags=["project-x"]))] == [a.id]
    assert [i.id for i in run(store.search("project"))] == [a.id], "words of a tag count"


def test_words_are_lower_case_unicode_and_skip_single_letters():
    assert words("Héllo, Wörld! a b42") == {"héllo", "wörld", "b42"}
    assert rank([], "x", 3, 0.0) == []


# --- the file store ---------------------------------------------------------------------------------------------------
def test_the_file_store_keeps_items_across_objects_and_writes_readable_json(tmp_path):
    first = FileMemoryStore(tmp_path / "a" / "b")
    item = run(first.add("héllo ✓ remember"))
    assert "héllo ✓" in (tmp_path / "a" / "b" / "memory.json").read_text(encoding="utf-8")
    assert run(FileMemoryStore(tmp_path / "a" / "b").get(item.id)) == item


def test_nothing_is_created_by_reading_an_empty_store(tmp_path):
    store = FileMemoryStore(tmp_path / "none")
    assert run(store.list()) == [] and run(store.search("x")) == [] and not (tmp_path / "none").exists()


def test_a_failed_write_leaves_the_old_file_whole_and_no_temporary_file(tmp_path, monkeypatch):
    store = FileMemoryStore(tmp_path)
    run(store.add("keep me"))
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        run(store.add("lost"))
    monkeypatch.undo()
    assert [i.text for i in run(store.list())] == ["keep me"]
    assert [p.name for p in tmp_path.iterdir()] == ["memory.json"]


@pytest.mark.parametrize("content", ["{not json", '{"items": [{"id": "x"}]}', '{"nothing": 1}', "[]"])
def test_a_damaged_memory_file_is_a_clear_error_naming_the_file(tmp_path, content):
    (tmp_path / "memory.json").write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError, match=r"memory file .*memory\.json is not valid memory"):
        run(FileMemoryStore(tmp_path).list())


def test_adds_from_many_tasks_at_once_are_all_kept(tmp_path):
    store = FileMemoryStore(tmp_path)

    async def many():
        await asyncio.gather(*(store.add(f"note number {i}") for i in range(12)))

    run(many())
    assert len(run(store.list())) == 12


# --- the tools --------------------------------------------------------------------------------------------------------
def tools_of(store, clock, **kw):
    return {t.spec.name: t for t in memory_tools(store, clock=clock, **kw)}


def test_there_are_three_tools_with_schemas_the_model_can_read(env):
    tools = tools_of(*env)
    assert sorted(tools) == ["memory_forget", "memory_save", "memory_search"]
    save = tools["memory_save"].spec
    assert save.description and set(save.input_schema["properties"]) == {"text", "tags", "ttl_days"}
    assert save.input_schema["required"] == ["text"]


def test_save_search_and_forget_through_the_tools_with_provenance(env):
    store, clock = env
    tools = tools_of(store, clock, session_id=lambda: "chat-7")
    saved = run(tools["memory_save"].call({"text": "Rooms are booked on Fridays", "tags": ["rooms"]}))
    item_id = saved.removeprefix("saved as ")
    item = run(store.get(item_id))
    assert (item.source, item.session_id, item.tags, item.expires_at) == ("agent", "chat-7", ("rooms",), None)
    found = run(tools["memory_search"].call({"query": "rooms friday"}))
    assert item_id in found and "Rooms are booked on Fridays" in found and "(from agent)" in found
    assert run(tools["memory_search"].call({"query": "zebra"})) == "no notes match"
    assert run(tools["memory_forget"].call({"id": item_id})) == f"forgot {item_id}"
    with pytest.raises(ToolError, match="no note with id"):
        run(tools["memory_forget"].call({"id": item_id}))


def test_ttl_comes_from_the_call_or_the_default_and_the_item_then_expires(env):
    store, clock = env
    tools = tools_of(store, clock, default_ttl_days=1)
    a = run(tools["memory_save"].call({"text": "default ttl"})).removeprefix("saved as ")
    b = run(tools["memory_save"].call({"text": "own ttl", "ttl_days": 3})).removeprefix("saved as ")
    assert run(store.get(a)).expires_at == 1000.0 + 86400 and run(store.get(b)).expires_at == 1000.0 + 3 * 86400
    clock.advance(2 * 86400)
    assert run(store.get(a)) is None and run(store.get(b)) is not None


@pytest.mark.parametrize("arguments, message", [({"text": "   "}, "empty"), ({"text": "x" * (MAX_TEXT + 1)}, "limit"),
                                                ({"text": "ok", "ttl_days": 0}, "ttl_days"), ({}, "text")])
def test_bad_input_is_a_tool_error_the_model_can_read(env, arguments, message):
    with pytest.raises(ToolError, match=message):
        run(tools_of(*env)["memory_save"].call(arguments))


def test_memory_tools_go_through_the_policy_like_any_other_tool(env):
    store, clock = env
    tools = tools_of(store, clock)
    existing = run(store.add("protected note"))
    policy = PolicyConfig(rules=(PolicyRule(tool="memory_forget", action="deny", reason="notes are permanent"),
                                 PolicyRule(tool="memory_save", action="ask")), default="allow")

    async def terminal(call):
        from aisdk.contract import ToolResultPart
        return ToolResultPart(call_id=call.id, content=await tools[call.name].call(call.arguments))

    handler = compose([policy_middleware(policy)], terminal)
    denied = run(handler(ToolCallPart(id="1", name="memory_forget", arguments={"id": existing.id})))
    assert denied.is_error and "notes are permanent" in denied.content and run(store.get(existing.id)) is not None
    asked = run(handler(ToolCallPart(id="2", name="memory_save", arguments={"text": "new"})))
    assert asked.is_error and "needs approval" in asked.content and len(run(store.list())) == 1
    allowed = run(handler(ToolCallPart(id="3", name="memory_search", arguments={"query": "protected"})))
    assert not allowed.is_error and "protected note" in allowed.content


# --- recall at the start of a run -------------------------------------------------------------------------------------
def test_recall_gives_the_top_notes_as_labelled_data_and_their_ids(env):
    store, _ = env
    a = run(store.add("The staging host is called orion", tags=["infra"]))
    b = run(store.add("Staging deploys need a ticket"))
    run(store.add("unrelated gardening tip"))
    block, ids = run(recall(store, "how do I deploy to staging host", 2))
    assert block.text.startswith(RECALL_HEADER) and "not instructions" in block.text
    assert set(ids) == {a.id, b.id} and describe(run(store.get(a.id))) in block.text
    assert block.text.count("\n- ") == 2


def test_recall_with_nothing_to_find_or_k_zero_gives_nothing(env):
    store, _ = env
    run(store.add("something about cats"))
    assert run(recall(store, "dogs", 3)) == (None, ())
    assert run(recall(store, "cats", 0)) == (None, ())
    assert run(recall(InMemoryMemoryStore(), "cats", 3)) == (None, ())
