"""A session store on disk: one JSON file per session in a folder.

A save writes a temporary file in the same folder, flushes it to disk and renames it over the session file, so a reader
sees the old file or the new one and never half of one, even if the process dies in the middle. Saves in one process are
serialised and checked against the version on disk. Two processes saving the same session are not locked against each
other: the version check catches a stale save, but two saves at the very same moment can both pass it.
"""
from __future__ import annotations  # the class has a method named ``list``, so ``list[str]`` below must stay a string

import asyncio
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Optional, Sequence, Union

from pydantic import ValidationError

from aisdk.contract.errors import ConfigError
from aisdk.contract.memory import Session
from aisdk.contract.messages import Message
from aisdk.ports.clock import Clock, SystemClock
from aisdk.ports.session import SessionConflict, check_session_id

_SUFFIX = ".json"


class FileSessionStore:
    """Sessions as ``<dir>/<session id>.json``. The folder is created on the first save."""

    def __init__(self, directory: Union[str, Path], clock: Optional[Clock] = None) -> None:
        self._dir = Path(directory)
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()

    def _path(self, session_id: str) -> Path:
        return self._dir / f"{check_session_id(session_id)}{_SUFFIX}"

    # --- the port --------------------------------------------------------------------------------------------------
    async def load(self, session_id: str) -> Optional[Session]:
        path = self._path(session_id)
        return await asyncio.to_thread(self._read, path)

    async def save(self, session_id: str, messages: Sequence[Message], expected_version: Optional[int]) -> int:
        path = self._path(session_id)
        return await asyncio.to_thread(self._write, path, session_id, tuple(messages), expected_version)

    async def list(self) -> list[str]:
        return await asyncio.to_thread(self._names)

    async def delete(self, session_id: str) -> bool:
        path = self._path(session_id)
        return await asyncio.to_thread(self._remove, path)

    # --- the work, in a thread -------------------------------------------------------------------------------------
    def _read(self, path: Path) -> Optional[Session]:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise ConfigError(f"cannot read the session file {path}: {e.strerror or e}") from None
        try:
            return Session.model_validate_json(text)
        except (ValidationError, ValueError) as e:
            raise ConfigError(f"the session file {path} is not a valid session: {_first_line(e)}") from None

    def _write(self, path: Path, session_id: str, messages: tuple[Message, ...], expected: Optional[int]) -> int:
        with self._lock:
            current = self._read(path)
            have = current.version if current is not None else None
            if have != expected:
                raise SessionConflict(f"session {session_id!r} is at version {have}, not {expected}: "
                                      "it was saved by someone else; load it again")
            version = (have or 0) + 1
            session = Session(session_id=session_id, version=version, messages=messages,
                              updated_at=self._clock.wall_time())
            self._dir.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self._dir, prefix=".tmp-", suffix=_SUFFIX)
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as out:
                    out.write(json.dumps(json.loads(session.model_dump_json()), ensure_ascii=False, indent=1))
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(temporary, path)
            except BaseException:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
                raise
            return version

    def _names(self) -> list[str]:
        if not self._dir.is_dir():
            return []
        names = []
        for entry in self._dir.iterdir():
            if entry.is_file() and entry.name.endswith(_SUFFIX):
                name = entry.name[: -len(_SUFFIX)]
                try:
                    names.append(check_session_id(name))
                except ConfigError:
                    continue  # a file that is not a session of ours (a temporary file, a stray file)
        return sorted(names)

    def _remove(self, path: Path) -> bool:
        with self._lock:
            try:
                path.unlink()
                return True
            except FileNotFoundError:
                return False


def _first_line(error: Exception) -> str:
    return str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
