"""Usage and cost on one convention, whatever the provider reports.

Providers disagree about what "input tokens" means. Anthropic reports ``input_tokens`` WITHOUT the tokens read from or
written to the cache, so the total is the sum of three numbers. OpenAI reports the total and says how many of them were
cached. The contract's convention (OpenTelemetry GenAI's) is the total: ``Usage.input_tokens`` counts every input
token, and ``cache_read_tokens`` and ``cache_write_tokens`` are parts of it. These functions convert.
"""
from typing import Any, Mapping, Optional

from aisdk.contract.errors import ConfigError
from aisdk.contract.events import Event, ModelResponded
from aisdk.contract.usage import Price, Usage


def _count(raw: Mapping[str, Any], *names: str) -> int:
    """The first of the fields that holds a whole number of tokens; 0 when there is none."""
    for name in names:
        value = raw.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return 0


def _part(raw: Mapping[str, Any], group: str, name: str) -> int:
    inner = raw.get(group)
    return _count(inner, name) if isinstance(inner, Mapping) else 0


def usage_from_anthropic(raw: Mapping[str, Any]) -> Usage:
    """From the ``usage`` object of an Anthropic answer."""
    read = _count(raw, "cache_read_input_tokens")
    write = _count(raw, "cache_creation_input_tokens")
    return Usage(input_tokens=_count(raw, "input_tokens") + read + write, output_tokens=_count(raw, "output_tokens"),
                 cache_read_tokens=read, cache_write_tokens=write)


def usage_from_openai(raw: Mapping[str, Any]) -> Usage:
    """From the ``usage`` object of an OpenAI answer, Chat Completions or Responses."""
    total = _count(raw, "prompt_tokens", "input_tokens")
    read = _part(raw, "prompt_tokens_details", "cached_tokens") or _part(raw, "input_tokens_details", "cached_tokens")
    write = _count(raw, "cache_write_tokens") or _part(raw, "input_tokens_details", "cache_write_tokens")
    return Usage(input_tokens=total, output_tokens=_count(raw, "completion_tokens", "output_tokens"),
                 cache_read_tokens=min(read, total), cache_write_tokens=min(write, max(0, total - min(read, total))))


def usage_from_deepseek(raw: Mapping[str, Any]) -> Usage:
    """From the ``usage`` object of a DeepSeek answer. It reports hits and misses and writes nothing to a cache."""
    hit, miss = _count(raw, "prompt_cache_hit_tokens"), _count(raw, "prompt_cache_miss_tokens")
    total = hit + miss or _count(raw, "prompt_tokens")
    return Usage(input_tokens=total, output_tokens=_count(raw, "completion_tokens"), cache_read_tokens=min(hit, total))


def usage_from_gemini(raw: Mapping[str, Any]) -> Usage:
    """From the ``usageMetadata`` object of a Gemini answer."""
    total = _count(raw, "promptTokenCount")
    return Usage(input_tokens=total, output_tokens=_count(raw, "candidatesTokenCount"),
                 cache_read_tokens=min(_count(raw, "cachedContentTokenCount"), total))


_READERS = {"anthropic": usage_from_anthropic, "openai": usage_from_openai, "deepseek": usage_from_deepseek,
            "gemini": usage_from_gemini}


def usage_from_provider(provider_id: str, raw: Mapping[str, Any]) -> Usage:
    """Convert what the provider named reported. A provider with no reader here raises ``ConfigError``."""
    reader = _READERS.get(provider_id)
    if reader is None:
        raise ConfigError(f"no usage format is known for the provider {provider_id!r}")
    return reader(raw)


def price_for(model: str, prices: Mapping[str, Price]) -> Optional[Price]:
    """The price of a model, looked up by ``provider/name`` and then by name alone; None when there is no price."""
    if model in prices:
        return prices[model]
    name = model.partition("/")[2] or model
    return prices.get(name)


def compute_cost(usage: Usage, price: Optional[Price]) -> Optional[float]:
    """The cost of a usage in USD, or None when there is no price: an unknown cost is not zero.

    Tokens read from the cache cost the cache-read price, and tokens written to it the cache-write price. A price with no
    cache price falls back to the input price, which can only overstate the cost, never hide it.
    """
    if price is None:
        return None
    cache_read = price.cache_read_per_mtok if price.cache_read_per_mtok is not None else price.input_per_mtok
    cache_write = price.cache_write_per_mtok if price.cache_write_per_mtok is not None else price.input_per_mtok
    plain = max(0, usage.input_tokens - usage.cache_read_tokens - usage.cache_write_tokens)
    cost = (plain * price.input_per_mtok + usage.cache_read_tokens * cache_read
            + usage.cache_write_tokens * cache_write + usage.output_tokens * price.output_per_mtok)
    return cost / 1_000_000


def call_hit_rates(events: "tuple[Event, ...] | list[Event]") -> list[Optional[float]]:
    """The cache hit rate of each model call of a run, in order; None for a call with no input."""
    return [e.usage.cache_hit_rate for e in events if isinstance(e, ModelResponded)]
