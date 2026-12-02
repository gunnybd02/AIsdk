"""A chain of models: when one gives up, the next takes over. A middleware for the model pipeline."""
from typing import Any, Sequence

from aisdk.contract.errors import InvalidRequestError, ModelError
from aisdk.contract.events import ModelFallback
from aisdk.core.pipeline import Handler, emit


class FallbackMiddleware:
    """Moves to the next model of the chain when a model fails for good.

    Put it OUTSIDE the retry middleware: a model is tried again first, and only when its attempts are used up does the
    next model get the request. Each model call starts again at the first model, so a bad moment of one provider does
    not pin the whole run to the fallback.

    A request the provider refuses as invalid is not passed on: another model would be sent the same request and
    refuse it too. A refused credential is passed on, because another provider has its own.

    Args:
        fallback: the models to try after the one in the request, in order, as ``provider/name``.
    """

    def __init__(self, fallback: Sequence[str]) -> None:
        self._fallback = tuple(fallback)

    async def __call__(self, request: Any, nxt: Handler) -> Any:
        models = list(dict.fromkeys([request.model, *self._fallback]))  # in order, each model once
        last: ModelError | None = None
        for position, model in enumerate(models):
            try:
                return await nxt(request if position == 0 else request.model_copy(update={"model": model}))
            except InvalidRequestError:
                raise
            except ModelError as error:
                last = error
                if position + 1 < len(models):
                    emit(ModelFallback(from_model=model, to_model=models[position + 1],
                                       reason=f"{type(error).__name__}: {error}"))
        assert last is not None
        raise last
