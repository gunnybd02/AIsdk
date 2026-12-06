"""Reading a project laid out for Claude Code as a ``Toolkit``: ``.mcp.json`` (its ``mcpServers``), the skills of
``.claude/skills`` and the instructions of ``CLAUDE.md`` and ``.claude/CLAUDE.md``.

Nothing secret is carried: a variable whose value is ``${NAME}``, or whose name looks secret (key, token, secret, password,
credential, auth), is passed by name; a header holding such a value is left out unless it is a bearer token named by a
variable. Each such choice is a warning, so the caller knows what the run's environment must give."""
import json
import re
from pathlib import Path
from typing import Mapping, Union

from aisdk.adapters.skills import discover_skills
from aisdk.contract.errors import ConfigError
from aisdk.contract.transfer import KitServer, KitSkill, Toolkit

SECRET_NAME = re.compile(r"key|token|secret|passw|credential|auth", re.I)
_REF = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)(:-[^}]*)?\}$")
_BEARER = re.compile(r"^Bearer \$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def _env(server: str, env: Mapping[str, object]) -> tuple[dict[str, str], tuple[str, ...], list[str]]:
    """A server's variables split into values safe to copy and names to pass, with a warning for each name passed."""
    copied, passed, warnings = {}, [], []
    for name, raw in env.items():
        value = str(raw)
        ref = _REF.match(value)
        if ref:
            passed.append(name)
            if ref.group(1) != name:
                warnings.append(f"server {server!r}: {name} came from ${{{ref.group(1)}}}; the run must set {name} itself")
        elif SECRET_NAME.search(name):
            passed.append(name)
            warnings.append(f"server {server!r}: {name} looks secret and is not copied; the run must set it")
        else:
            copied[name] = value
    return copied, tuple(passed), warnings


def _server(name: str, spec: Mapping[str, object]) -> tuple[KitServer, list[str]]:
    kind = str(spec.get("type") or ("http" if spec.get("url") else "stdio"))
    if kind in ("http", "sse"):
        headers, bearer, warnings = {}, None, []
        for header, raw in dict(spec.get("headers") or {}).items():
            value = str(raw)
            match = _BEARER.match(value)
            if header.lower() == "authorization" and match:
                bearer = match.group(1)
            elif _REF.match(value) or SECRET_NAME.search(header) or header.lower() == "authorization":
                warnings.append(f"server {name!r}: the header {header} holds a secret and is left out")
            else:
                headers[header] = value
        warnings += [f"server {name!r}: the sse transport is written as streamable HTTP"] if kind == "sse" else []
        return KitServer(name=name, transport="http", url=str(spec.get("url") or ""), headers=headers, bearer_env=bearer), warnings
    if not spec.get("command"):
        raise ConfigError(f".mcp.json: the server {name!r} has neither a command nor a url")
    env, passed, warnings = _env(name, dict(spec.get("env") or {}))
    return KitServer(name=name, command=str(spec["command"]), args=tuple(str(a) for a in spec.get("args") or ()), env=env,
                     env_from=passed), warnings


def read_claude_project(path: Union[str, Path]) -> Toolkit:
    """The kit of a Claude Code project at ``path``. A missing file is simply not there; a malformed one is a ``ConfigError``."""
    root = Path(path)
    if not root.is_dir():
        raise ConfigError(f"the source {root} is not a folder")
    servers, warnings = [], []
    mcp_file = root / ".mcp.json"
    if mcp_file.is_file():
        try:
            data = json.loads(mcp_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ConfigError(f"{mcp_file} is not JSON: {e}") from e
        for name, spec in dict(data.get("mcpServers") or {}).items() if isinstance(data, dict) else ():
            server, notes = _server(name, spec if isinstance(spec, dict) else {})
            servers.append(server)
            warnings += notes
    skills_dir = root / ".claude" / "skills"
    skills = discover_skills([skills_dir]) if skills_dir.is_dir() else ()
    instructions = "\n\n".join(p.read_text(encoding="utf-8").strip() for p in (root / "CLAUDE.md", root / ".claude" / "CLAUDE.md")
                               if p.is_file())
    return Toolkit(skills=tuple(KitSkill(name=s.name, folder=str(s.folder)) for s in skills), servers=tuple(servers),
                   instructions=instructions + ("\n" if instructions else ""), warnings=tuple(warnings))
