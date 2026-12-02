"""The cache policy and the price, as middleware for the model pipeline."""
from typing import Any, Mapping, Optional

from aisdk.contract.config import CacheConfig
from aisdk.contract.model import ModelRequest, ModelResponse
from aisdk.contract.usage import Price
from aisdk.core.cache.capabilities import CacheRules, load_rules
from aisdk.core.cache.normalize import compute_cost, price_for
from aisdk.core.cache.policy import apply_cache_policy
from aisdk.core.pipeline import Handler


class CacheMiddleware:
    """Marks every request for caching by the rule of the provider that will get it.

    Put it INSIDE a fallback middleware, so that when the call moves to another model, the request is marked again by the
    rule of that model.
    """

    def __init__(self, config: Optional[CacheConfig] = None, rules: Optional[CacheRules] = None) -> None:
        self._config = config or CacheConfig()
        self._rules = rules or load_rules()

    async def __call__(self, request: ModelRequest, nxt: Handler) -> ModelResponse:
        return await nxt(apply_cache_policy(request, self._rules, self._config))


class PricingMiddleware:
    """Fills in the cost of each answer from the prices the user gave, by the model that really answered.

    An answer whose model has no price keeps its cost unknown (None), so a cost cap can see that it cannot be checked.
    """

    def __init__(self, prices: Mapping[str, Price]) -> None:
        self._prices = dict(prices)

    async def __call__(self, request: Any, nxt: Handler) -> ModelResponse:
        response: ModelResponse = await nxt(request)
        if response.usage.cost_usd is not None:
            return response
        cost = compute_cost(response.usage, price_for(response.model, self._prices))
        if cost is None:
            return response
        return response.model_copy(update={"usage": response.usage.model_copy(update={"cost_usd": cost})})
