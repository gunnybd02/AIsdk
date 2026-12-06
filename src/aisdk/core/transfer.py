"""Transfer, pure: a ``Toolkit`` filtered by what the configuration takes, and written out for a target harness as a
``TransferPlan`` (files, skill copies, variables). Reading the kit and writing the folder are the adapters'.

Each writer says the version of its harness it was checked with: their configuration formats change between versions.

- ``codex`` (checked with Codex 0.174): ``config.toml`` with the gateway as model provider (Responses wire, the run's headers,
  stream retries) and one ``[mcp_servers.<name>]`` per server (variables passed by name with ``env_vars``); skills under
  ``skills/``, read by Codex from its home; the instructions as the home's ``AGENTS.md``.
- ``dsh`` (checked with the DeepSeek harness 0.2.2-rc.5): a headless profile whose pi-ai route ``aisdk`` is the gateway (Chat
  wire, the run's headers) and one ``dsh-mcp-client`` row per server, inserted by the profile's patch; skills under
  ``skills/``. dsh reads the project's
  ``CLAUDE.md`` itself, so the instructions are not copied.
"""
import fnmatch
import json
import re
from typing import Callable, Mapping

from aisdk.contract.transfer import KitServer, Toolkit, TransferConfig, TransferPlan

HOME = "{home}"  # stands for the run's folder in a plan's variables
DSH_BUNDLES = ("@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless")
_ENV_REF = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")

Writer = Callable[[Toolkit, TransferConfig], TransferPlan]


def taken(kit: Toolkit, config: TransferConfig) -> Toolkit:
    """The kit with only the skills and servers the configuration names (``*`` takes all), and no instructions when it
    leaves them out; a name it gives that the kit lacks is a warning."""
    include = config.include

    def keep(name: str, patterns: tuple[str, ...]) -> bool:
        """Whether a name matches one of the patterns."""
        return any(fnmatch.fnmatchcase(name, p) for p in patterns)

    missing = [f"no {kind} named {p!r} to take" for kind, names, patterns in
               (("skill", [s.name for s in kit.skills], include.skills), ("MCP server", [s.name for s in kit.servers], include.mcp))
               for p in patterns if not any(fnmatch.fnmatchcase(n, p) for n in names) and p != "*"]
    return Toolkit(skills=tuple(s for s in kit.skills if keep(s.name, include.skills)),
                   servers=tuple(s for s in kit.servers if keep(s.name, include.mcp)),
                   instructions=kit.instructions if include.instructions else "", warnings=(*kit.warnings, *missing))


def _toml(value: object) -> str:
    """A value as TOML: strings and lists through JSON (valid TOML for these), tables inline, booleans and numbers as is."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Mapping):
        return "{ " + ", ".join(f"{json.dumps(k)} = {_toml(v)}" for k, v in value.items()) + " }"
    return json.dumps(list(value) if isinstance(value, tuple) else value)


def _header_split(headers: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Headers with fixed values, and headers whose value is ``${NAME}`` (header -> NAME), for a harness that reads the
    second kind from its environment."""
    fixed, from_env = {}, {}
    for name, value in headers.items():
        ref = _ENV_REF.match(value)
        (from_env.__setitem__(name, ref.group(1)) if ref else fixed.__setitem__(name, value))
    return fixed, from_env


def _codex_server(server: KitServer) -> list[str]:
    lines = ["", f"[mcp_servers.{json.dumps(server.name)}]"]
    if server.transport == "http":
        lines.append(f"url = {_toml(server.url)}")
        lines += [f"bearer_token_env_var = {_toml(server.bearer_env)}"] if server.bearer_env else []
        lines += [f"http_headers = {_toml(server.headers)}"] if server.headers else []
        return lines
    lines += [f"command = {_toml(server.command)}", f"args = {_toml(server.args)}"]
    lines += [f"env = {_toml(server.env)}"] if server.env else []
    lines += [f"env_vars = {_toml(server.env_from)}"] if server.env_from else []
    return lines


def write_codex(kit: Toolkit, config: TransferConfig) -> TransferPlan:
    """The kit for Codex: its ``config.toml``, its skills and its ``AGENTS.md``, in its home (``CODEX_HOME``)."""
    target, gateway = config.target, config.gateway
    fixed, from_env = _header_split(gateway.headers)
    lines = [f"model = {_toml(target.model)}", 'model_provider = "aisdk"', f"approval_policy = {_toml(target.approval)}",
             f"sandbox_mode = {_toml(target.sandbox)}", "check_for_update_on_startup = false"]
    lines += [f"model_reasoning_effort = {_toml(target.effort)}"] if target.effort else []
    lines += ["", "[model_providers.aisdk]", 'name = "AIsdk gateway"', f"base_url = {_toml(gateway.url + '/v1')}",
              f"env_key = {_toml(gateway.key_env)}", 'wire_api = "responses"', f"stream_max_retries = {gateway.stream_retries}"]
    lines += [f"http_headers = {_toml(fixed)}"] if fixed else []
    lines += [f"env_http_headers = {_toml(from_env)}"] if from_env else []
    if target.sandbox == "workspace-write":
        lines += ["", "[sandbox_workspace_write]", f"network_access = {_toml(target.network)}"]
    for server in kit.servers:
        lines += _codex_server(server)
    files = {"config.toml": "\n".join(lines) + "\n"}
    if kit.instructions.strip():
        files["AGENTS.md"] = kit.instructions
    return TransferPlan(files=files, copies=tuple((s.folder, f"skills/{s.name}") for s in kit.skills),
                        env={"CODEX_HOME": HOME}, warnings=kit.warnings)


def _yaml(value: object, indent: int = 0) -> str:
    """A value as YAML lines: mappings and lists in block form, strings through JSON, ``EnvRef`` as dsh's ``!!js`` tag."""
    pad = " " * indent
    if isinstance(value, Mapping):
        out = []
        for k, v in value.items():
            if isinstance(v, (Mapping, list, tuple)) and v:
                out.append(f"{pad}{k}:\n{_yaml(v, indent + 2)}")
            else:
                out.append(f"{pad}{k}: {_scalar(v)}")
        return "\n".join(out)
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            inner = _yaml(item, indent + 2)
            out.append(f"{pad}- {inner.lstrip()}" if isinstance(item, Mapping) else f"{pad}- {_scalar(item)}")
        return "\n".join(out)
    return pad + _scalar(value)


class EnvRef(str):
    """A value dsh reads from its process environment at start (written as ``!!js process.env.NAME``)."""


def _scalar(value: object) -> str:
    if isinstance(value, EnvRef):
        return f"!!js process.env.{value}"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (Mapping, list, tuple)):
        return "{}" if isinstance(value, Mapping) else "[]"
    return json.dumps(value)


def _dsh_row(server: KitServer) -> dict[str, object]:
    if server.transport == "http":
        headers: dict[str, object] = {**server.headers}
        if server.bearer_env:
            headers["Authorization"] = EnvRef(server.bearer_env)  # the bearer token itself, from the run's environment
        config: dict[str, object] = {"serverName": server.name, "transport": "streamable-http", "url": server.url,
                                     **({"headers": headers} if headers else {})}
    else:
        env: dict[str, object] = {**server.env, **{name: EnvRef(name) for name in server.env_from}}
        config = {"serverName": server.name, "transport": "stdio", "command": server.command, "args": list(server.args),
                  **({"env": env} if env else {})}
    return {"id": f"mcp-{server.name}", "name": "@deepseek-ai/dsh-mcp-client", "config": config}


def write_dsh(kit: Toolkit, config: TransferConfig) -> TransferPlan:
    """The kit for the DeepSeek harness: a headless profile (gateway route, MCP rows) and its skills, in ``DSH_HOME``."""
    target, gateway = config.target, config.gateway
    headers = {name: (EnvRef(ref.group(1)) if (ref := _ENV_REF.match(value)) else value) for name, value in gateway.headers.items()}
    route = {"apiKeyEnv": gateway.key_env, "api": "openai-completions", "baseURL": gateway.url + "/v1",
             "models": [{"id": target.model}], **({"headers": headers} if headers else {})}
    default = {"provider": "aisdk", "model": target.model, **({"reasoningEffort": target.effort} if target.effort else {})}
    patch: list[dict[str, object]] = [{"id": "llm-pi-ai", "config": {"providers": {"aisdk": route}}},
                                      {"id": "agent-default-model", "config": default}]
    rows = [_dsh_row(s) for s in kit.servers]
    if rows:
        patch.append({"insert": rows})  # a profile adds plugin rows through its patch; its cordis.yml stays empty
    package = {"name": "dsh-profile-headless", "private": True, "dependencies": {}, "dsh": {"profile": {"bundles": list(DSH_BUNDLES)}}}
    profile = "profiles/headless/"
    files = {profile + "cordis.yml": "[]\n", profile + "cordis.patch.yml": _yaml(patch) + "\n",
             profile + "package.json": json.dumps(package, indent=2) + "\n",
             profile + "pnpm-workspace.yaml": "packages:\n  - .\n\nnodeLinker: hoisted\nautoInstallPeers: false\n"}
    notes = (["dsh reads the project's CLAUDE.md itself: the instructions are not copied"] if kit.instructions.strip() else [])
    return TransferPlan(files=files, copies=tuple((s.folder, f"skills/{s.name}") for s in kit.skills),
                        env={"DSH_HOME": HOME}, warnings=(*kit.warnings, *notes))


WRITERS: dict[str, Writer] = {"codex": write_codex, "dsh": write_dsh}
