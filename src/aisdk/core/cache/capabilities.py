"""What each provider can do about prompt caching, read from a data file."""
import json
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Literal, Mapping, Optional, Union

from aisdk.contract.errors import ConfigError
from aisdk.contract.model import split_model

Kind = Literal["breakpoints", "key", "implicit"]
_KINDS = ("breakpoints", "key", "implicit")


@dataclass(frozen=True)
class ProviderCache:
    """How one provider caches. ``max_breakpoints`` and ``ttls`` only mean something for ``breakpoints``."""

    kind: Kind
    max_breakpoints: int = 0
    ttls: tuple[str, ...] = ()


@dataclass(frozen=True)
class CacheRules:
    """The caching rules of every provider that is listed."""

    providers: Mapping[str, ProviderCache]

    def for_model(self, model: str) -> Optional[ProviderCache]:
        """The rule of the provider in a ``provider/name`` string, or None when the provider is not listed."""
        return self.providers.get(split_model(model)[0])


def rules_from_dict(data: Mapping[str, Any]) -> CacheRules:
    """Build rules from the shape of ``rules.json``; a wrong shape raises ``ConfigError`` that says where."""
    providers = data.get("providers")
    if not isinstance(providers, Mapping):
        raise ConfigError("cache rules: 'providers' must be an object")
    parsed: dict[str, ProviderCache] = {}
    for name, rule in providers.items():
        if not isinstance(rule, Mapping) or rule.get("kind") not in _KINDS:
            raise ConfigError(f"cache rules: provider {name!r} needs a 'kind' of {', '.join(_KINDS)}")
        maximum = rule.get("max_breakpoints", 0)
        if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum < 0:
            raise ConfigError(f"cache rules: provider {name!r} has a bad 'max_breakpoints'")
        if rule["kind"] == "breakpoints" and maximum < 1:
            raise ConfigError(f"cache rules: provider {name!r} caches by breakpoints and needs 'max_breakpoints' of 1 or more")
        parsed[name] = ProviderCache(kind=rule["kind"], max_breakpoints=maximum, ttls=tuple(rule.get("ttls", ())))
    return CacheRules(providers=parsed)


def load_rules(path: Optional[Union[str, Path]] = None) -> CacheRules:
    """The rules of the file given, or the ones shipped with the SDK."""
    if path is None:
        text = resources.files("aisdk.core.cache").joinpath("rules.json").read_text(encoding="utf-8")
    else:
        text = Path(path).read_text(encoding="utf-8")
    try:
        return rules_from_dict(json.loads(text))
    except json.JSONDecodeError as e:
        raise ConfigError(f"cache rules: not valid JSON ({e})") from None
