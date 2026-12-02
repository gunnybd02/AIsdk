"""A run store on disk: one JSON file per run, replaced atomically on every save.

A save writes a temporary file in the same folder, flushes it and renames it over the run file, so a reader sees the old
checkpoint or the new one and never half of one, even if the process dies in the middle: that is the point of a durable
run. Saves in one process are serialised and checked against the version on disk; two processes saving at the very same
moment are not locked against each other.
"""
from __future__ import annotations  # the class has a method named ``list``

import asyncio
import os
import tempfile
import threading
from pathlib import Path
from typing import Optional, Union

from pydantic import ValidationError

from aisdk.contract.durable import RunCheckpoint
from aisdk.contract.errors import ConfigError
from aisdk.ports.clock import Clock, SystemClock
from aisdk.ports.runstore import check_run_id, stored

_SUFFIX = ".json"


class FileRunStore:
    """Checkpoints as ``<dir>/<run id>.json``. The folder is created on the first save."""

    def __init__(self, directory: Union[str, Path], clock: Optional[Clock] = None) -> None:
        self._dir = Path(directory)
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()

    def _path(self, run_id: str) -> Path:
        return self._dir / f"{check_run_id(run_id)}{_SUFFIX}"

    async def load(self, run_id: str) -> Optional[RunCheckpoint]:
        return await asyncio.to_thread(self._read, self._path(run_id))

    async def save(self, checkpoint: RunCheckpoint, expected_version: Optional[int]) -> RunCheckpoint:
        path = self._path(checkpoint.run_id)
        return await asyncio.to_thread(self._write, path, checkpoint, expected_version)

    async def list(self) -> list[str]:
        return await asyncio.to_thread(self._names)

    async def delete(self, run_id: str) -> bool:
        return await asyncio.to_thread(self._remove, self._path(run_id))

    def _read(self, path: Path) -> Optional[RunCheckpoint]:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise ConfigError(f"cannot read the run file {path}: {e.strerror or e}") from None
        try:
            return RunCheckpoint.model_validate_json(text)
        except (ValidationError, ValueError) as e:
            first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
            raise ConfigError(f"the run file {path} is not a valid run checkpoint: {first}") from None

    def _write(self, path: Path, checkpoint: RunCheckpoint, expected: Optional[int]) -> RunCheckpoint:
        with self._lock:
            kept = stored(checkpoint, self._read(path), expected, self._clock.wall_time())
            self._dir.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self._dir, prefix=".tmp-", suffix=_SUFFIX)
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as out:
                    out.write(kept.model_dump_json(indent=1))
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(temporary, path)
            except BaseException:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
                raise
            return kept

    def _names(self) -> list[str]:
        if not self._dir.is_dir():
            return []
        names = []
        for entry in self._dir.iterdir():
            if entry.is_file() and entry.name.endswith(_SUFFIX):
                try:
                    names.append(check_run_id(entry.name[: -len(_SUFFIX)]))
                except ConfigError:
                    continue  # a temporary or stray file
        return sorted(names)

    def _remove(self, path: Path) -> bool:
        with self._lock:
            try:
                path.unlink()
                return True
            except FileNotFoundError:
                return False
