"""Cache groups: sessions of one model put together a few at a time, so they can share a prompt cache without all landing on
one cache key. The gateway uses them for a cache key per group (``cache.key_scope = "group"``) and for the warm-up, where the
first call of each later session of a group waits for the first call of the group's leader."""
import hashlib
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Placement:
    """Where a call's session sits: its group's cache key, whether the session leads the group (it came first), and whether
    this is the session's first call."""

    key: str
    leader: bool
    first: bool


@dataclass
class CacheGroups:
    """Sessions of each model, in the order they came, ``size`` to a group. Pure: the caller holds a lock around it."""

    size: int = 3
    _placed: dict[tuple[str, str], tuple[str, bool]] = field(default_factory=dict)
    _count: dict[str, int] = field(default_factory=dict)

    def place(self, model: str, session: str) -> Placement:
        """The placement of a call of ``session`` on ``model``; a new session joins the newest group of its model, or starts
        the next one when that group is full."""
        known = self._placed.get((model, session))
        if known is not None:
            return Placement(known[0], known[1], first=False)
        index = self._count.get(model, 0)
        self._count[model] = index + 1
        number, leader = divmod(index, self.size)[0], index % self.size == 0
        key = "aisdk-" + hashlib.sha256(f"{model}|{number}".encode()).hexdigest()[:16]
        self._placed[(model, session)] = (key, leader)
        return Placement(key, leader, first=True)
