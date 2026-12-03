"""What each model and provider can do about prompt caching, read from a data file.

How a prompt is cached depends on the MODEL (Claude needs marks, most others are cached by the host on their own), not on the
shape of the API that carries the request: Claude through OpenRouter's OpenAI-style API still needs marks. So a rule is looked
up by the model's family first, and by the provider (the first part of the model string) only when no family matches.
"""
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
class Family:
    """A rule for every model whose own name contains ``match`` (case ignored), through the providers in ``via`` (all when empty)."""

    match: str
    rule: ProviderCache
    via: tuple[str, ...] = ()


@dataclass(frozen=True)
class CacheRules:
    """The caching rules: by model family first, then by provider."""

    providers: Mapping[str, ProviderCache]
    families: tuple[Family, ...] = ()

    def for_model(self, model: str) -> Optional[ProviderCache]:
        """The rule for a ``provider/name`` model string: the first family whose word is in the name (and whose ``via``
        allows the provider), else the provider's rule, else None."""
        provider, name = split_model(model)
        lowered = name.lower()
        for family in self.families:
            if family.match in lowered and (not family.via or provider in family.via):
                return family.rule
        return self.providers.get(provider)


def _rule(what: str, rule: Any) -> ProviderCache:
    if not isinstance(rule, Mapping) or rule.get("kind") not in _KINDS:
        raise ConfigError(f"cache rules: {what} needs a 'kind' of {', '.join(_KINDS)}")
    maximum = rule.get("max_breakpoints", 0)
    if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum < 0:
        raise ConfigError(f"cache rules: {what} has a bad 'max_breakpoints'")
    if rule["kind"] == "breakpoints" and maximum < 1:
        raise ConfigError(f"cache rules: {what} caches by breakpoints and needs 'max_breakpoints' of 1 or more")
    return ProviderCache(kind=rule["kind"], max_breakpoints=maximum, ttls=tuple(rule.get("ttls", ())))


def rules_from_dict(data: Mapping[str, Any]) -> CacheRules:
    """Build rules from the shape of ``rules.json``; a wrong shape raises ``ConfigError`` that says where.

    ``families`` is optional, so a rules file written before families existed still reads the same."""
    providers = data.get("providers")
    if not isinstance(providers, Mapping):
        raise ConfigError("cache rules: 'providers' must be an object")
    parsed = {name: _rule(f"provider {name!r}", rule) for name, rule in providers.items()}
    raw_families = data.get("families", [])
    if not isinstance(raw_families, list):
        raise ConfigError("cache rules: 'families' must be a list")
    families = []
    for index, family in enumerate(raw_families):
        match = family.get("match") if isinstance(family, Mapping) else None
        if not isinstance(match, str) or not match.strip():
            raise ConfigError(f"cache rules: family {index + 1} needs a 'match' word")
        via = family.get("via", [])
        if not isinstance(via, list) or not all(isinstance(v, str) for v in via):
            raise ConfigError(f"cache rules: family {match!r} has a bad 'via'")
        families.append(Family(match=match.strip().lower(), rule=_rule(f"family {match!r}", family), via=tuple(via)))
    return CacheRules(providers=parsed, families=tuple(families))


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
