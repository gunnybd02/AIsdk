"""Claude Code's subagent files (``.claude/agents/*.md``) read as AIsdk subagents, so one set of definitions serves both.

A file is a front matter between ``---`` lines, then the system prompt::

    ---
    name: reviewer
    description: Reviews a change for bugs, most serious first.
    tools: Read, Grep
    model: haiku
    ---
    You review code changes...

``name`` and ``description`` are needed. ``tools`` is a comma list (or ``[a, b]``, or ``- a`` lines); left out, the subagent gets
every tool of the parent, as in Claude Code. Claude Code's tool names (``Read``, ``Grep``...) become this agent's names through
``tool_map``; a name with no entry stays as it is and must be a tool of the parent. ``model`` is an alias turned into a model
string by ``model_map`` (``inherit`` or none: the parent's model), or a model string itself. Other keys (``color``...) mean
nothing here: they are kept in the warnings, not silently dropped. The reader needs no YAML library: the front matter of these
files is flat ``key: value`` lines.
"""
from pathlib import Path
from typing import Mapping, Optional, Union

from aisdk.contract.errors import ConfigError
from aisdk.contract.subagents import SubagentConfig

ALL_TOOLS = "*"
KNOWN = {"name", "description", "tools", "model"}


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_front_matter(text: str, source: str = "subagent file") -> tuple[dict[str, object], str]:
    """The keys of the front matter (``tools`` as a list) and the body after it."""
    lines = text.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        raise ConfigError(f"{source}: a subagent file starts with a --- line, then its keys, then another --- line")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ConfigError(f"{source}: the front matter has no closing --- line") from None
    keys: dict[str, object] = {}
    current: Optional[str] = None
    for number, raw in enumerate(lines[1:end], start=2):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw.lstrip().startswith("- ") and current is not None:  # a list under the key before
            listed = keys.setdefault(current, [])
            if not isinstance(listed, list):
                raise ConfigError(f"{source}:{number}: {current} has a value and a list")
            listed.append(_unquote(raw.lstrip()[2:]))
            continue
        key, sep, value = raw.partition(":")
        if not sep or not key.strip() or key != key.lstrip():
            raise ConfigError(f"{source}:{number}: not a key: value line: {raw.strip()!r}")
        current = key.strip()
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            keys[current] = [_unquote(v) for v in value[1:-1].split(",") if v.strip()]
        elif value:
            keys[current] = _unquote(value)
    return keys, "\n".join(lines[end + 1:]).strip()


def subagent_from_file(path: Union[str, Path], *, tool_map: Optional[Mapping[str, str]] = None,
                       model_map: Optional[Mapping[str, str]] = None) -> tuple[SubagentConfig, list[str]]:
    """One subagent and the warnings about what in its file means nothing here."""
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"{file}: cannot read it: {e.strerror or e}") from None
    keys, body = parse_front_matter(text, str(file))
    warnings = [f"{file}: {key} is not used by AIsdk" for key in sorted(set(keys) - KNOWN)]
    for needed in ("name", "description"):
        if not isinstance(keys.get(needed), str) or not keys[needed]:
            raise ConfigError(f"{file}: {needed} is needed")
    raw_tools = keys.get("tools")
    if raw_tools is None:
        tools: tuple[str, ...] = (ALL_TOOLS,)
    else:
        names = raw_tools if isinstance(raw_tools, list) else [t for t in str(raw_tools).split(",")]
        tools = tuple(dict.fromkeys((tool_map or {}).get(n.strip(), n.strip()) for n in names if n.strip()))
    alias = keys.get("model")
    model: Optional[str] = None
    if isinstance(alias, str) and alias and alias != "inherit":
        if alias in (model_map or {}):
            model = (model_map or {})[alias]
        elif "/" in alias:
            model = alias
        else:
            raise ConfigError(f"{file}: model {alias!r} is an alias of Claude Code; say which model it means here in "
                              f"[multiagent.model_map], for example {alias} = \"openrouter/anthropic/claude-{alias}-5.5\"")
    try:
        config = SubagentConfig(name=keys["name"], description=keys["description"], system=body, tools=tools, model=model,
                                source=str(file))
    except ValueError as e:
        raise ConfigError(f"{file}: {e}") from None
    return config, warnings


def load_claude_agents(folder: Union[str, Path], *, tool_map: Optional[Mapping[str, str]] = None,
                       model_map: Optional[Mapping[str, str]] = None) -> tuple[list[SubagentConfig], list[str]]:
    """Every ``*.md`` file of the folder, by file name, and the warnings."""
    root = Path(folder)
    if not root.is_dir():
        raise ConfigError(f"{root}: there is no folder of subagents here")
    found, warnings = [], []
    for file in sorted(root.glob("*.md")):
        config, said = subagent_from_file(file, tool_map=tool_map, model_map=model_map)
        found.append(config)
        warnings += said
    return found, warnings
