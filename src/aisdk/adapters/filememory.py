"""A memory store on disk: one JSON file holding all the items, replaced atomically on every change.

Like the file session store: a change writes a temporary file, flushes it and renames it over the old one, so a reader sees
the old file or the new one. Changes in one process are serialised; two processes changing the file at the same moment can
lose one change. The notes are stored as plain text: do not keep secrets in them.
"""
from __future__ import annotations  # the class has a method named ``list``

import asyncio
import json
import os
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Optional, Sequence, Union

from pydantic import ValidationError

from aisdk.contract.errors import ConfigError
from aisdk.contract.memory import MemoryItem
from aisdk.ports.clock import Clock, SystemClock
from aisdk.ports.memory import is_live, rank

FILE_NAME = "memory.json"


class FileMemoryStore:
    """Items in ``<dir>/memory.json``. The folder is made on the first change."""

    def __init__(self, directory: Union[str, Path], clock: Optional[Clock] = None) -> None:
        self._dir = Path(directory)
        self._path = self._dir / FILE_NAME
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()

    async def add(self, text: str, *, tags: Sequence[str] = (), source: str = "agent", session_id: Optional[str] = None,
                  expires_at: Optional[float] = None) -> MemoryItem:
        return await asyncio.to_thread(self._add, text, tuple(tags), source, session_id, expires_at)

    async def get(self, item_id: str) -> Optional[MemoryItem]:
        now = self._clock.wall_time()
        items = await asyncio.to_thread(self._read)
        return next((i for i in items if i.id == item_id and is_live(i, now)), None)

    async def search(self, query: str, limit: int = 5, tags: Sequence[str] = ()) -> list[MemoryItem]:
        return rank(await asyncio.to_thread(self._read), query, limit, self._clock.wall_time(), tags)

    async def list(self, limit: Optional[int] = None) -> list[MemoryItem]:
        now = self._clock.wall_time()
        live = sorted((i for i in await asyncio.to_thread(self._read) if is_live(i, now)),
                      key=lambda i: (-i.updated_at, i.id))
        return live if limit is None else live[:limit]

    async def delete(self, item_id: str) -> bool:
        return await asyncio.to_thread(self._delete, item_id)

    # --- the work, in a thread -------------------------------------------------------------------------------------
    def _read(self) -> list[MemoryItem]:
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as e:
            raise ConfigError(f"cannot read the memory file {self._path}: {e.strerror or e}") from None
        try:
            data = json.loads(text)
            return [MemoryItem.model_validate(raw) for raw in data["items"]]
        except (ValueError, KeyError, TypeError, ValidationError) as e:
            raise ConfigError(f"the memory file {self._path} is not valid memory: {_first_line(e)}") from None

    def _write(self, items: Sequence[MemoryItem]) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self._dir, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                out.write(json.dumps({"items": [i.model_dump(mode="json") for i in items]}, ensure_ascii=False, indent=1))
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, self._path)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise

    def _add(self, text: str, tags: tuple[str, ...], source: str, session_id: Optional[str],
             expires_at: Optional[float]) -> MemoryItem:
        with self._lock:
            now = self._clock.wall_time()
            items = [i for i in self._read() if is_live(i, now)]  # expired items are dropped when the file is rewritten
            item = MemoryItem(id=uuid.uuid4().hex[:12], text=text, tags=tags, source=source, session_id=session_id,
                              created_at=now, updated_at=now, expires_at=expires_at)
            self._write(items + [item])
            return item

    def _delete(self, item_id: str) -> bool:
        with self._lock:
            items = self._read()
            kept = [i for i in items if i.id != item_id]
            if len(kept) == len(items):
                return False
            self._write(kept)
            return True


def _first_line(error: Exception) -> str:
    return str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
