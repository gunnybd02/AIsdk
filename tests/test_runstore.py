"""Run stores: the same checks for both, and the file store's care when a process dies while writing."""
import asyncio
import os

import pytest

from aisdk.adapters.filerun import FileRunStore
from aisdk.contract import Message, RunCheckpoint
from aisdk.contract.errors import ConfigError
from aisdk.core.runstore import InMemoryRunStore
from aisdk.ports.runstore import RunConflict, RunStore
from aisdk.testkit import FakeClock


def run(coro):
    return asyncio.run(coro)


def cp(run_id="r1", text="hi", **kw):
    return RunCheckpoint(run_id=run_id, version=1, status="running", messages=(Message.user(text),), **kw)


@pytest.fixture(params=["memory", "file"])
def store(request, tmp_path):
    clock = FakeClock(start=500.0)
    return InMemoryRunStore(clock) if request.param == "memory" else FileRunStore(tmp_path / "runs", clock)


def test_a_store_is_a_run_store(store):
    assert isinstance(store, RunStore)


def test_save_gives_back_the_stored_checkpoint_and_load_reads_the_same(store):
    assert run(store.load("r1")) is None
    first = run(store.save(cp(), None))
    assert first.version == 1 and first.updated_at == 500.0
    assert run(store.load("r1")) == first
    second = run(store.save(cp(text="more", steps=2), 1))
    assert second.version == 2 and run(store.load("r1")).steps == 2


def test_a_save_based_on_an_old_version_or_on_nothing_is_refused_and_writes_nothing(store):
    run(store.save(cp(), None))
    run(store.save(cp(text="two"), 1))
    for stale in (None, 1, 7):
        with pytest.raises(RunConflict, match="another process"):
            run(store.save(cp(text="lost"), stale))
    assert run(store.load("r1")).messages[0].text == "two" and run(store.load("r1")).version == 2
    with pytest.raises(RunConflict):
        run(store.save(cp(run_id="new"), 3))
    assert run(store.load("new")) is None


def test_list_is_sorted_and_delete_removes(store):
    for name in ("b", "a"):
        run(store.save(cp(run_id=name), None))
    assert run(store.list()) == ["a", "b"]
    assert run(store.delete("a")) is True and run(store.delete("a")) is False
    assert run(store.list()) == ["b"] and run(store.load("a")) is None


@pytest.mark.parametrize("bad", ["", "a/b", "../x", "..", ".hidden", "a b", "x" * 129])
def test_an_id_that_could_leave_the_folder_is_refused_by_every_method(store, bad):
    for call in (lambda: store.load(bad), lambda: store.delete(bad)):
        with pytest.raises(ConfigError, match="not allowed"):
            run(call())
    with pytest.raises(ConfigError, match="not allowed"):
        run(store.save(cp(run_id=bad), None))


def test_a_write_that_fails_leaves_the_old_checkpoint_whole_and_no_temporary_file(tmp_path, monkeypatch):
    store = FileRunStore(tmp_path)
    run(store.save(cp(text="old"), None))
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        run(store.save(cp(text="new"), 1))
    monkeypatch.undo()
    assert run(store.load("r1")).messages[0].text == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["r1.json"]


def test_a_failed_flush_is_the_same_as_a_crash_the_old_file_is_intact(tmp_path, monkeypatch):
    store = FileRunStore(tmp_path)
    run(store.save(cp(text="old"), None))
    monkeypatch.setattr(os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("io error")))
    with pytest.raises(OSError):
        run(store.save(cp(text="new"), 1))
    monkeypatch.undo()
    assert run(store.load("r1")).messages[0].text == "old" and [p.name for p in tmp_path.iterdir()] == ["r1.json"]


def test_a_damaged_file_is_an_error_naming_it_and_stray_files_are_not_listed(tmp_path):
    store = FileRunStore(tmp_path)
    (tmp_path / "broken.json").write_text("{nope", encoding="utf-8")
    (tmp_path / ".tmp-x.json").write_text("half", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"run file .*broken\.json is not a valid run checkpoint"):
        run(store.load("broken"))
    run(store.save(cp(), None))
    assert run(store.list()) == ["broken", "r1"]


def test_a_run_survives_a_new_store_object_and_the_folder_is_made_on_first_save(tmp_path):
    folder = tmp_path / "deep" / "runs"
    assert run(FileRunStore(folder).list()) == [] and not folder.exists()
    run(FileRunStore(folder).save(cp(text="héllo ✓"), None))
    assert "héllo ✓" in (folder / "r1.json").read_text(encoding="utf-8")
    assert run(FileRunStore(folder).save(cp(), 1)).version == 2


def test_saves_from_many_tasks_at_once_let_exactly_one_win_each_version(tmp_path):
    store = FileRunStore(tmp_path)
    run(store.save(cp(), None))

    async def race():
        return await asyncio.gather(*(store.save(cp(text=str(i)), 1) for i in range(6)), return_exceptions=True)

    results = run(race())
    assert sum(isinstance(r, RunCheckpoint) for r in results) == 1
    assert sum(isinstance(r, RunConflict) for r in results) == 5
