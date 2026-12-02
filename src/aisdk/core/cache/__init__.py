"""Prompt cache: where to mark a prompt for each provider, and usage and cost on one convention.

The rules of the providers are data (``rules.json``), not code. Adapters may import this package: it is pure.
"""
from aisdk.core.cache.capabilities import CacheRules, ProviderCache, load_rules, rules_from_dict
from aisdk.core.cache.middleware import CacheMiddleware, PricingMiddleware
from aisdk.core.cache.normalize import (
    call_hit_rates, compute_cost, price_for, usage_from_anthropic, usage_from_deepseek, usage_from_gemini,
    usage_from_openai, usage_from_provider,
)
from aisdk.core.cache.policy import apply_cache_policy, strip_breakpoints

__all__ = [
    "CacheRules", "ProviderCache", "load_rules", "rules_from_dict", "CacheMiddleware", "PricingMiddleware",
    "call_hit_rates", "compute_cost", "price_for", "usage_from_anthropic", "usage_from_deepseek", "usage_from_gemini",
    "usage_from_openai", "usage_from_provider", "apply_cache_policy", "strip_breakpoints",
]
