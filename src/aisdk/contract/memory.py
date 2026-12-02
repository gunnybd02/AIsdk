"""Data kept between runs: a saved conversation (``Session``) and one thing the agent remembers (``MemoryItem``)."""
from typing import Optional

from pydantic import Field

from aisdk.contract.messages import Frozen, Message


class Session(Frozen):
    """A saved conversation. ``version`` goes up by one on each save; a save names the version it was based on, so two
    writers cannot overwrite each other without noticing."""

    session_id: str
    version: int = Field(ge=1)
    messages: tuple[Message, ...]
    updated_at: float = 0.0


class MemoryItem(Frozen):
    """One thing remembered for the long term, with where it came from.

    ``source`` says who wrote it: ``agent`` (through a memory tool), ``user`` (through code or the command line) or any
    other label an application chooses. ``session_id`` is the conversation it was written in, when there was one.
    Times are seconds since the epoch. An item past ``expires_at`` is no longer found.
    """

    id: str
    text: str = Field(min_length=1)
    tags: tuple[str, ...] = ()
    source: str = "agent"
    session_id: Optional[str] = None
    created_at: float = 0.0
    updated_at: float = 0.0
    expires_at: Optional[float] = None
