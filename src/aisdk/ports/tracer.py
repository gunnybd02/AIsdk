"""The tracer port."""
from typing import Protocol, runtime_checkable

from aisdk.contract.events import Event


@runtime_checkable
class Tracer(Protocol):
    """Reads the event stream of a run, one event at a time, in order."""

    def on_event(self, event: Event) -> None:
        """Called for every event. Must not raise: the run does not wait for a slow or broken tracer."""
        ...
