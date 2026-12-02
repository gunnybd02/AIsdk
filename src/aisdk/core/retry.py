"""Retry with a growing pause, and a time limit for each model call. A middleware for the model pipeline."""
import asyncio
import random
from typing import Any, Callable, Optional

from aisdk.contract.config import RetryConfig
from aisdk.contract.errors import ModelError, ModelTimeoutError
from aisdk.contract.events import Retrying
from aisdk.core.pipeline import Handler, emit
from aisdk.ports.clock import Clock, SystemClock


class RetryMiddleware:
    """Tries a model call again when the error says a retry can help (rate limit, server error, timeout).

    The pause before attempt ``n + 1`` is ``base_delay_s * 2**(n-1)``, capped at ``max_delay_s``, then scaled by a jitter
    between 0.5 and 1 so that many callers do not come back together. When the provider says how long to wait
    (``retry_after``), the pause is at least that long, but never more than ``max_delay_s``. An error that a retry
    cannot fix (a refused request, bad credentials) is raised at once.

    Args:
        config: attempts, pauses and the time limit of one call.
        clock: where pauses are waited; a test passes a fake one.
        jitter: returns the factor applied to the pause; a test passes ``lambda: 1.0`` for exact numbers.
    """

    def __init__(self, config: Optional[RetryConfig] = None, clock: Optional[Clock] = None,
                 jitter: Optional[Callable[[], float]] = None) -> None:
        self._config = config or RetryConfig()
        self._clock = clock or SystemClock()
        self._jitter = jitter or (lambda: random.uniform(0.5, 1.0))

    def _pause(self, attempt: int, error: ModelError) -> float:
        cfg = self._config
        backoff = min(cfg.max_delay_s, cfg.base_delay_s * (2 ** (attempt - 1))) * self._jitter()
        if error.retry_after is not None:
            backoff = max(backoff, min(error.retry_after, cfg.max_delay_s))
        return backoff

    async def _once(self, request: Any, nxt: Handler) -> Any:
        limit = self._config.timeout_s
        if limit is None:
            return await nxt(request)
        try:
            return await asyncio.wait_for(nxt(request), timeout=limit)
        except TimeoutError:
            raise ModelTimeoutError(f"the model call took longer than {limit} seconds") from None

    async def __call__(self, request: Any, nxt: Handler) -> Any:
        attempt = 1
        while True:
            try:
                return await self._once(request, nxt)
            except ModelError as error:
                if not error.retryable or attempt >= self._config.max_attempts:
                    raise
                pause = self._pause(attempt, error)
                emit(Retrying(attempt=attempt, delay_s=pause, error=f"{type(error).__name__}: {error}"))
                await self._clock.sleep(pause)
                attempt += 1
