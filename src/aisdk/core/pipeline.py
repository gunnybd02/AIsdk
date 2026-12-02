"""The pipeline: hooks around every model call and every tool call, all with one shape.

A middleware gets the request and ``next``, and returns the response. It can change the request, change the response,
or answer without calling ``next`` at all (to block a call). Middleware is listed outermost first: with ``[A, B, C]``
the order is A, B, C, the call, C, B, A.

For a model call the request is a ``ModelRequest`` and the response a ``ModelResponse``. For a tool call the request is
a ``ToolCallPart`` and the response a ``ToolResultPart``.
"""
import inspect
from contextvars import ContextVar
from typing import Any, Awaitable, Callable, Optional, Sequence

from aisdk.contract.events import Event

Handler = Callable[[Any], Awaitable[Any]]
Middleware = Callable[[Any, Handler], Awaitable[Any]]

event_sink: ContextVar[Optional[Callable[[Event], None]]] = ContextVar("aisdk_event_sink", default=None)


def emit(event: Event) -> None:
    """Put an event in the stream of the run that is calling. Does nothing outside a run. The runner stamps it."""
    sink = event_sink.get()
    if sink is not None:
        sink(event)


def compose(middleware: Sequence[Middleware], terminal: Handler) -> Handler:
    """One handler from a list of middleware and the call they wrap. The first middleware is the outermost."""
    handler = terminal
    for layer in reversed(list(middleware)):
        handler = _bind(layer, handler)
    return handler


def _bind(layer: Middleware, inner: Handler) -> Handler:
    async def call(request: Any) -> Any:
        return await layer(request, inner)
    return call


def before(fn: Callable[[Any], Any]) -> Middleware:
    """A middleware that runs ``fn(request)`` first. If ``fn`` returns something, that replaces the request."""
    async def middleware(request: Any, nxt: Handler) -> Any:
        changed = fn(request)
        if inspect.isawaitable(changed):
            changed = await changed
        return await nxt(request if changed is None else changed)
    return middleware


def after(fn: Callable[[Any, Any], Any]) -> Middleware:
    """A middleware that runs ``fn(request, response)`` last. If ``fn`` returns something, that replaces the response."""
    async def middleware(request: Any, nxt: Handler) -> Any:
        response = await nxt(request)
        changed = fn(request, response)
        if inspect.isawaitable(changed):
            changed = await changed
        return response if changed is None else changed
    return middleware
