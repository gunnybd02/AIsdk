"""Agent harnesses as plain descriptions: how each is pointed at the AIsdk gateway, and how it is run on one task without a
terminal. The gateway does the rest the same way for all of them (pinned hosts, cache, ledger, budget), and every number of a
run is read from the gateway's ledger, not from the harness's own output: adding a harness needs a description, not a reader.

    harness -> AIsdk gateway (127.0.0.1) -> OpenRouter -> the pinned host

Three wire formats: Claude Code speaks Anthropic Messages, Codex speaks OpenAI Responses, the DeepSeek harness (dsh) speaks
OpenAI Chat Completions through its pi-ai route. None of them gets a real key: each sends a placeholder, and the network proxy
of this environment adds the key on the way to OpenRouter. None runs with a permission bypass: Claude Code accepts edits with a
narrow shell, Codex and dsh run in their own workspace-write sandbox.
"""
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc_replay as cr  # noqa: E402

KEY_ENV = "AISDK_GATEWAY_KEY"  # the variable a harness reads its key from; it holds a placeholder
CODEX_VERSION = "0.174.0"
STREAM_RETRIES = 20  # Codex's stream_max_retries for the gateway's provider (its default is 5)
DSH_VERSION = "0.2.2-rc.5"
DSH_BUNDLES = ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless"]


@dataclass(frozen=True)
class Harness:
    """One harness: its name, the wire format it speaks, its program and the version the experiments pinned."""

    name: str
    wire: str  # anthropic | openai | responses
    program: str
    version: Optional[str] = None

    def installed(self) -> bool:
        """Whether its program is on the PATH."""
        return shutil.which(self.program) is not None

    def prepare(self, home: Path, base_url: str, model: str, effort: Optional[str],
                headers: Optional[Mapping[str, str]] = None) -> dict[str, str]:
        """Write the harness's configuration under ``home`` (its own home folder for this run) and return the variables to
        add to its environment. ``base_url`` is the gateway's root; ``headers`` go on every call it makes to the gateway (the
        run naming itself, for the gateway's observation tags)."""
        raise NotImplementedError

    def command(self, task: str, model: str, workspace: Path) -> list[str]:
        """The command that answers ``task`` in ``workspace`` and exits."""
        raise NotImplementedError


class ClaudeCode(Harness):
    def prepare(self, home: Path, base_url: str, model: str, effort: Optional[str],
                headers: Optional[Mapping[str, str]] = None) -> dict[str, str]:
        return {"CLAUDE_CONFIG_DIR": str(home), "ANTHROPIC_BASE_URL": base_url, "ANTHROPIC_AUTH_TOKEN": cr.PLACEHOLDER,
                "ANTHROPIC_API_KEY": "", "DISABLE_AUTOUPDATER": "1",
                # its helper calls (titles, summaries) default to a Claude model: keep every call on the model measured
                "ANTHROPIC_SMALL_FAST_MODEL": model, "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
                **({"ANTHROPIC_CUSTOM_HEADERS": "\n".join(f"{k}: {v}" for k, v in headers.items())} if headers else {})}

    def command(self, task: str, model: str, workspace: Path) -> list[str]:
        return cr.claude_command(task, cr.MAX_TURNS, model=model)


class Codex(Harness):
    def prepare(self, home: Path, base_url: str, model: str, effort: Optional[str],
                headers: Optional[Mapping[str, str]] = None) -> dict[str, str]:
        lines = [f"model = {json.dumps(model)}", 'model_provider = "aisdk"', 'approval_policy = "never"',
                 'sandbox_mode = "workspace-write"', "check_for_update_on_startup = false"]
        if effort:
            lines.append(f"model_reasoning_effort = {json.dumps(effort)}")
        lines += ["", "[model_providers.aisdk]", 'name = "AIsdk gateway"', f"base_url = {json.dumps(base_url + '/v1')}",
                  f"env_key = {json.dumps(KEY_ENV)}", 'wire_api = "responses"',
                  # the flex tier refuses calls with an empty stream when it is busy; Codex's default of 5 retries gave up after
                  # 10 seconds when eight sessions ran at once
                  f"stream_max_retries = {STREAM_RETRIES}",
                  *([f"http_headers = {{ {', '.join(f'{json.dumps(k)} = {json.dumps(v)}' for k, v in headers.items())} }}"]
                    if headers else []),
                  # the sandbox still holds writes to the workspace; network is let through because the repository's tests start
                  # servers on 127.0.0.1, and without it pytest hangs (the first smoke run)
                  "", "[sandbox_workspace_write]", "network_access = true"]
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"CODEX_HOME": str(home), KEY_ENV: cr.PLACEHOLDER}

    def command(self, task: str, model: str, workspace: Path) -> list[str]:
        return ["codex", "exec", "--json", "--skip-git-repo-check", "--ephemeral", "--sandbox", "workspace-write",
                "-m", model, "-C", str(workspace), task]


class DeepSeekHarness(Harness):
    def prepare(self, home: Path, base_url: str, model: str, effort: Optional[str],
                headers: Optional[Mapping[str, str]] = None) -> dict[str, str]:
        profile = home / "profiles" / "headless"
        profile.mkdir(parents=True, exist_ok=True)
        (profile / "cordis.yml").write_text("[]\n", encoding="utf-8")
        (profile / "package.json").write_text(json.dumps({"name": "dsh-profile-headless", "private": True, "dependencies": {},
                                                          "dsh": {"profile": {"bundles": DSH_BUNDLES}}}, indent=2) + "\n",
                                              encoding="utf-8")
        (profile / "pnpm-workspace.yaml").write_text("packages:\n  - .\n\nnodeLinker: hoisted\nautoInstallPeers: false\n",
                                                     encoding="utf-8")
        default = {"provider": "aisdk", "model": model, **({"reasoningEffort": effort} if effort else {})}
        patch = [{"id": "llm-pi-ai", "config": {"providers": {"aisdk": {
                     "apiKeyEnv": KEY_ENV, "api": "openai-completions", "baseURL": base_url + "/v1", "models": [{"id": model}],
                     **({"headers": dict(headers)} if headers else {})}}}},
                 {"id": "agent-default-model", "config": default}]
        (profile / "cordis.patch.yml").write_text(json.dumps(patch, indent=2) + "\n", encoding="utf-8")  # JSON is YAML
        return {"DSH_HOME": str(home), KEY_ENV: cr.PLACEHOLDER}

    def command(self, task: str, model: str, workspace: Path) -> list[str]:
        return ["dsh", "--profile", "headless", "--json", "--permission-mode", "workspace-write", "--approval-policy", "never",
                task]


HARNESSES = {
    "claude-code": ClaudeCode("claude-code", "anthropic", "claude"),
    "codex": Codex("codex", "responses", "codex", CODEX_VERSION),
    "dsh": DeepSeekHarness("dsh", "openai", "dsh", DSH_VERSION),
}
