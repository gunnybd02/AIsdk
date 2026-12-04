"""What the stores on disk share: a folder, a clock, a lock, and a file replaced atomically.

A save writes a temporary file in the same folder, flushes it to disk and renames it over the target, so a reader sees the
old file or the new one and never half of one, even if the process dies in the middle.
"""
import os
import tempfile
import threading
from pathlib import Path
from typing import Callable, Optional, Union

from aisdk.contract.errors import ConfigError
from aisdk.ports.clock import Clock, SystemClock


class JsonFolder:
    """The folder of a store, the clock that stamps its saves, and the lock that serialises them in one process."""

    def __init__(self, directory: Union[str, Path], clock: Optional[Clock] = None) -> None:
        self._dir = Path(directory)
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()

    def _replace(self, path: Path, text: str) -> None:
        """Put ``text`` in ``path`` atomically; the folder is made when missing. Call it holding the lock."""
        self._dir.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self._dir, prefix=".tmp-", suffix=path.suffix)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                out.write(text)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, path)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise

    def _remove(self, path: Path) -> bool:
        with self._lock:
            try:
                path.unlink()
                return True
            except FileNotFoundError:
                return False

    def _names(self, suffix: str, check: Callable[[str], str]) -> list[str]:
        """The names of the files with this suffix that ``check`` accepts, sorted; a temporary or stray file is skipped."""
        if not self._dir.is_dir():
            return []
        names = []
        for entry in self._dir.iterdir():
            if entry.is_file() and entry.name.endswith(suffix):
                try:
                    names.append(check(entry.name[: -len(suffix)]))
                except ConfigError:
                    continue
        return sorted(names)


def first_line(error: Exception) -> str:
    """The first line of an error's message, or its class name when it has none."""
    return str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
