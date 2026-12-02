"""The session store port: where saved conversations live. Memory, files, a database: the core does not know which."""
import re
from typing import Optional, Protocol, Sequence, runtime_checkable

from aisdk.contract.errors import AisdkError, ConfigError
from aisdk.contract.memory import Session
from aisdk.contract.messages import Message

_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class SessionConflict(AisdkError):
    """A save was based on a version that is no longer the current one: someone else saved in between."""


def check_session_id(session_id: str) -> str:
    """Return the id if it is safe to use as a file name, else raise ``ConfigError``.

    Letters, digits, ``_``, ``-`` and ``.``; it starts with a letter or digit; at most 128 characters; no ``..``. So an id
    can never name a path outside the folder of a file store.
    """
    if not isinstance(session_id, str) or not _SESSION_ID.match(session_id) or ".." in session_id:
        raise ConfigError(f"session id {session_id!r} is not allowed: use letters, digits, '_', '-' and '.', "
                          "starting with a letter or digit, at most 128 characters")
    return session_id


@runtime_checkable
class SessionStore(Protocol):
    """Saves conversations by id. Every method may be slow; none may block the event loop."""

    async def load(self, session_id: str) -> Optional[Session]:
        """The saved session, or None when there is none."""
        ...

    async def save(self, session_id: str, messages: Sequence[Message], expected_version: Optional[int]) -> int:
        """Save the messages and return the new version.

        ``expected_version`` is the version the caller read (None for a session that does not exist yet). When it is not
        the current version, nothing is written and ``SessionConflict`` is raised.
        """
        ...

    async def list(self) -> list[str]:
        """The ids of the saved sessions, sorted."""
        ...

    async def delete(self, session_id: str) -> bool:
        """Remove a session. True when there was one."""
        ...
