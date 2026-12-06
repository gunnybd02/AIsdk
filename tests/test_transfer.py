"""Transfer: a Claude Code project's kit (skills, MCP servers, instructions) written out for Codex and for the DeepSeek
harness, pointed at the gateway, in a folder of the run's own; nothing secret copied, nothing of the source or of the user's
own harness homes touched, and other targets added by plugin."""
import json
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from aisdk.contract.errors import ConfigError
from aisdk.contract.transfer import Toolkit, TransferPlan
from aisdk.transfer import prepare, transfer_config_from_dict

SECRET = "sk-very-secret-123"
HEADER_SECRET = "abc-header-secret"


def project(root: Path) -> Path:
    """A small Claude Code project: two MCP servers, two skills, instructions."""
    (root / ".claude" / "skills" / "alpha").mkdir(parents=True)
    (root / ".claude" / "skills" / "alpha" / "SKILL.md").write_text("---\nname: alpha\ndescription: The alpha skill.\n---\nDo alpha.\n")
    (root / ".claude" / "skills" / "alpha" / "notes.md").write_text("more alpha\n")
    (root / ".claude" / "skills" / "beta").mkdir()
    (root / ".claude" / "skills" / "beta" / "SKILL.md").write_text("---\nname: beta\ndescription: The beta skill.\n---\nDo beta.\n")
    (root / "CLAUDE.md").write_text("Always run the tests.\n")
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "code": {"command": "python3", "args": ["-I", "server.py", "."],
                 "env": {"LOG_LEVEL": "info", "API_TOKEN": SECRET, "DB_URL": "${DB_URL}", "OTHER": "${ELSEWHERE}"}},
        "docs": {"type": "http", "url": "https://docs.example/mcp",
                 "headers": {"Authorization": "Bearer ${DOCS_TOKEN}", "X-Team": "blue", "X-Api-Key": HEADER_SECRET}},
    }}))
    return root


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def config(source: Path, harness: str, home: Path = None, **extra) -> object:
    data = {"source": {"path": str(source)}, "target": {"harness": harness, "model": "openai/gpt-6-luna", "effort": "low",
                                                        **({"home": str(home)} if home else {})},
            "gateway": {"url": "http://127.0.0.1:8787", "headers": {"X-Run-Id": "${RUN_ID}", "X-Team": "blue"}}}
    for key, value in extra.items():
        data[key] = {**data.get(key, {}), **value}
    return transfer_config_from_dict(data)


# ---------------------------------------------------------------- Codex


def test_codex_gets_the_gateway_the_servers_the_skills_and_the_instructions(tmp_path):
    source = project(tmp_path / "proj")
    result = prepare(config(source, "codex", tmp_path / "run"), environ={})
    home = result.home
    assert result.env["CODEX_HOME"] == str(home) and result.env["AISDK_GATEWAY_KEY"] == "held-by-the-gateway"
    toml = tomllib.loads((home / "config.toml").read_text())
    assert (toml["model"], toml["model_provider"], toml["model_reasoning_effort"]) == ("openai/gpt-6-luna", "aisdk", "low")
    provider = toml["model_providers"]["aisdk"]
    assert (provider["base_url"], provider["wire_api"], provider["env_key"], provider["stream_max_retries"]) == (
        "http://127.0.0.1:8787/v1", "responses", "AISDK_GATEWAY_KEY", 20)
    assert provider["http_headers"] == {"X-Team": "blue"} and provider["env_http_headers"] == {"X-Run-Id": "RUN_ID"}
    code, docs = toml["mcp_servers"]["code"], toml["mcp_servers"]["docs"]
    assert (code["command"], code["args"], code["env"]) == ("python3", ["-I", "server.py", "."], {"LOG_LEVEL": "info"})
    assert set(code["env_vars"]) == {"API_TOKEN", "DB_URL", "OTHER"}, "passed by name, never by value"
    assert docs == {"url": "https://docs.example/mcp", "bearer_token_env_var": "DOCS_TOKEN", "http_headers": {"X-Team": "blue"}}
    assert (home / "skills" / "alpha" / "SKILL.md").exists() and (home / "skills" / "alpha" / "notes.md").exists()
    assert (home / "skills" / "beta" / "SKILL.md").exists()
    assert (home / "AGENTS.md").read_text().strip() == "Always run the tests."
    assert result.files == ("AGENTS.md", "config.toml", "skills/alpha", "skills/beta")
    assert toml["sandbox_workspace_write"] == {"network_access": True}


# ---------------------------------------------------------------- the DeepSeek harness


def test_dsh_gets_a_profile_routed_to_the_gateway_with_one_mcp_row_per_server_and_the_skills(tmp_path):
    yaml = pytest.importorskip("yaml")

    class Loader(yaml.SafeLoader):
        pass

    Loader.add_constructor("tag:yaml.org,2002:js", lambda loader, node: ("js", loader.construct_scalar(node)))
    source = project(tmp_path / "proj")
    result = prepare(config(source, "dsh", tmp_path / "run", target={"model": "deepseek/x", "effort": None}), environ={})
    profile = result.home / "profiles" / "headless"
    assert result.env["DSH_HOME"] == str(result.home)
    patch = yaml.load((profile / "cordis.patch.yml").read_text(), Loader=Loader)
    route = patch[0]["config"]["providers"]["aisdk"]
    assert (route["baseURL"], route["api"], route["apiKeyEnv"], route["models"]) == (
        "http://127.0.0.1:8787/v1", "openai-completions", "AISDK_GATEWAY_KEY", [{"id": "deepseek/x"}])
    assert route["headers"] == {"X-Run-Id": ("js", "process.env.RUN_ID"), "X-Team": "blue"}
    assert patch[1] == {"id": "agent-default-model", "config": {"provider": "aisdk", "model": "deepseek/x"}}
    assert yaml.safe_load((profile / "cordis.yml").read_text()) == [], "a profile adds its rows through the patch"
    rows = patch[2]["insert"]
    assert [r["name"] for r in rows] == ["@deepseek-ai/dsh-mcp-client"] * 2
    code, docs = (r["config"] for r in rows)
    assert (code["serverName"], code["transport"], code["command"], code["args"]) == ("code", "stdio", "python3", ["-I", "server.py", "."])
    assert code["env"] == {"LOG_LEVEL": "info", "API_TOKEN": ("js", "process.env.API_TOKEN"), "DB_URL": ("js", "process.env.DB_URL"),
                           "OTHER": ("js", "process.env.OTHER")}
    assert docs == {"serverName": "docs", "transport": "streamable-http", "url": "https://docs.example/mcp",
                    "headers": {"X-Team": "blue", "Authorization": ("js", "process.env.DOCS_TOKEN")}}
    assert json.loads((profile / "package.json").read_text())["dsh"]["profile"]["bundles"] == ["@deepseek-ai/dsh-base",
                                                                                              "@deepseek-ai/dsh-headless"]
    assert (result.home / "skills" / "beta" / "SKILL.md").exists() and not (result.home / "AGENTS.md").exists()
    assert any("reads the project's CLAUDE.md itself" in w for w in result.warnings)


# ---------------------------------------------------------------- safety, choice, plugins


def test_nothing_secret_is_written_and_each_choice_is_a_warning(tmp_path):
    source = project(tmp_path / "proj")
    for harness in ("codex", "dsh"):
        result = prepare(config(source, harness, tmp_path / harness), environ={"RUN_ID": "r1"})
        text = "".join(p.read_text() for p in result.home.rglob("*") if p.is_file())
        assert SECRET not in text and HEADER_SECRET not in text
    warnings = " | ".join(result.warnings)
    assert "API_TOKEN looks secret and is not copied" in warnings and "the run must set OTHER itself" in warnings
    assert "the header X-Api-Key holds a secret and is left out" in warnings


def test_the_source_and_the_user_s_own_homes_are_never_written(tmp_path, monkeypatch):
    source = project(tmp_path / "proj")
    before = tree(source)
    first = prepare(config(source, "codex"), environ={})
    second = prepare(config(source, "codex"), environ={})
    assert tree(source) == before, "the source project is read, never written"
    assert first.home != second.home and source not in first.home.parents, "each run gets a new folder of its own"
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    for own in (".codex", ".dsh"):
        with pytest.raises(ConfigError, match="the user's own harness keeps"):
            prepare(config(source, "codex", tmp_path / "user" / own), environ={})
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "x").write_text("x")
    with pytest.raises(ConfigError, match="already holds files"):
        prepare(config(source, "codex", tmp_path / "busy"), environ={})


def test_include_takes_only_what_it_names_and_says_what_it_did_not_find(tmp_path):
    source = project(tmp_path / "proj")
    result = prepare(config(source, "codex", tmp_path / "run", include={"skills": ["alpha"], "mcp": ["docs", "nope"],
                                                                           "instructions": False}), environ={})
    toml = tomllib.loads((result.home / "config.toml").read_text())
    assert list(toml["mcp_servers"]) == ["docs"] and not (result.home / "AGENTS.md").exists()
    assert (result.home / "skills" / "alpha").exists() and not (result.home / "skills" / "beta").exists()
    assert "no MCP server named 'nope' to take" in result.warnings


def test_the_home_may_name_variables_and_an_unknown_target_says_what_is_there(tmp_path):
    source = project(tmp_path / "proj")
    result = prepare(config(source, "codex", target={"home": "${RUN_DIR}/codex"}), environ={"RUN_DIR": str(tmp_path / "r")})
    assert result.home == (tmp_path / "r" / "codex").resolve()
    with pytest.raises(ConfigError, match="no transfer target 'opencode'. Available: codex, dsh"):
        prepare(config(source, "opencode"), environ={}, entry_points=lambda: [])


def test_a_target_registered_by_another_package_is_used_with_no_change_to_aisdk(tmp_path):
    def write_plain(kit: Toolkit, cfg) -> TransferPlan:
        names = ",".join(s.name for s in kit.servers)
        return TransferPlan(files={"plain.txt": f"{cfg.target.model} {names}\n"}, env={"PLAIN_HOME": "{home}"})

    entry = SimpleNamespace(name="plain", load=lambda: write_plain)
    broken = SimpleNamespace(name="broken", load=lambda: (_ for _ in ()).throw(ImportError("no module named x")))
    source = project(tmp_path / "proj")
    result = prepare(config(source, "plain", tmp_path / "run"), environ={}, entry_points=lambda: [entry, broken])
    assert (result.home / "plain.txt").read_text() == "openai/gpt-6-luna code,docs\n"
    assert result.env["PLAIN_HOME"] == str(result.home)
    with pytest.raises(ConfigError, match="could not be loaded: ImportError"):
        prepare(config(source, "broken", tmp_path / "run2"), environ={}, entry_points=lambda: [entry, broken])


def test_a_wrong_configuration_or_source_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="target"):
        transfer_config_from_dict({"source": {"path": "."}})
    with pytest.raises(ConfigError, match="gateway.url"):
        transfer_config_from_dict({"target": {"harness": "codex", "model": "m"}, "gateway": {"url": "ftp://x"}})
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / ".mcp.json").write_text("{not json")
    with pytest.raises(ConfigError, match="is not JSON"):
        prepare(config(tmp_path / "bad", "codex"), environ={})
    with pytest.raises(ConfigError, match="is not a folder"):
        prepare(config(tmp_path / "missing", "codex"), environ={})
