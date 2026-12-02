"""The memory store port: notes kept for the long term, across conversations.

The helpers here are plain functions every store shares, so two stores rank and expire the same way.
"""
import re
from typing import Optional, Protocol, Sequence, runtime_checkable

from aisdk.contract.memory import MemoryItem

_WORD = re.compile(r"\w+", re.UNICODE)


def words(text: str) -> set[str]:
    """The lower-case words of a text; words of one character are left out."""
    return {w for w in _WORD.findall(text.lower()) if len(w) >= 2}


def is_live(item: MemoryItem, now: float) -> bool:
    """False once the item is past its ``expires_at``."""
    return item.expires_at is None or item.expires_at > now


def rank(items: Sequence[MemoryItem], query: str, limit: int, now: float, tags: Sequence[str] = ()) -> list[MemoryItem]:
    """The best matches for a query: live items that carry every tag, scored by how many query words they contain.

    Words of the text and of the tags count. Items with no matching word are not returned. Equal scores: newest first,
    then by id, so the order is always the same.
    """
    wanted = words(query)
    if not wanted or limit <= 0:
        return []
    scored = []
    for item in items:
        if not is_live(item, now) or any(t not in item.tags for t in tags):
            continue
        score = len(wanted & (words(item.text) | {w for tag in item.tags for w in words(tag)}))
        if score:
            scored.append((-score, -item.updated_at, item.id, item))
    scored.sort(key=lambda row: row[:3])
    return [row[3] for row in scored[:limit]]


@runtime_checkable
class MemoryStore(Protocol):
    """Keeps memory items. Every method may be slow; none may block the event loop."""

    async def add(self, text: str, *, tags: Sequence[str] = (), source: str = "agent", session_id: Optional[str] = None,
                  expires_at: Optional[float] = None) -> MemoryItem:
        """Keep a new item. The store gives it an id and the times."""
        ...

    async def get(self, item_id: str) -> Optional[MemoryItem]:
        """One item, or None when there is none or it has expired."""
        ...

    async def search(self, query: str, limit: int = 5, tags: Sequence[str] = ()) -> list[MemoryItem]:
        """The best matches, see ``rank``."""
        ...

    async def list(self, limit: Optional[int] = None) -> list[MemoryItem]:
        """The live items, newest first."""
        ...

    async def delete(self, item_id: str) -> bool:
        """Forget an item. True when there was one."""
        ...
