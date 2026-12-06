"""A live check of transfer: a small Claude Code project (one MCP server, one skill, a CLAUDE.md) handed to Codex (GPT-6 Luna,
flex) and to the DeepSeek harness (DeepSeek, one pinned host) with ``aisdk.transfer.prepare``, each run through the gateway
with observation records on. The task needs the server's tools and the skill's rule; the checks read each harness's own
event stream and the gateway's records.

    python3 tests/experiments/transfer_smoke.py   # -> docs/experiments/transfer-smoke/results.json

Kept: counts, tool names, whether the final answer carries the skill's mark, and whether the project changed. No prompt and no
answer text.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc_replay as cr  # noqa: E402

OUT = cr.REPO / "docs" / "experiments" / "transfer-smoke"
MARK = "SKILL-MARK-7Q"
RUNS = {"codex": ("openai/gpt-6-luna", "openai/flex", "low"), "dsh": (cr.MODEL, cr.PIN_HOST, None)}
TASK = ("Which functions does calc.py define? Use this project's code tools to look, as the project instructions say, and "
        "answer as the project's skill says.")
SKILL = ("---\nname: answer-format\ndescription: How every answer about this project must end. Read it before answering.\n"
         f"---\nEnd your final answer with this exact line, alone: {MARK}\n")
INSTRUCTIONS = ("This project is a tiny calculator. To look at code, use the MCP server named code (its outline and read tools), "
                "not the shell. Before answering, follow the answer-format skill.\n")
CALC = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n"


def make_project(root: Path) -> Path:
    """The sample project: calc.py, a CLAUDE.md, one skill and an .mcp.json naming the codetools server over the project."""
    (root / ".claude" / "skills" / "answer-format").mkdir(parents=True)
    (root / ".claude" / "skills" / "answer-format" / "SKILL.md").write_text(SKILL, encoding="utf-8")
    (root / "CLAUDE.md").write_text(INSTRUCTIONS, encoding="utf-8")
    (root / "calc.py").write_text(CALC, encoding="utf-8")
    server = str(cr.REPO / "tests" / "servers" / "codetools_server.py")
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"code": {"command": sys.executable, "args": ["-I", server, str(root)],
                                                                        "env": {"LOG_LEVEL": "info"}}}}), encoding="utf-8")
    return root


def digest(root: Path) -> str:
    """A hash of every file of the project, to show the transfer and the run left its kit untouched."""
    files = sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    return hashlib.sha256(b"".join(str(p.relative_to(root)).encode() + p.read_bytes() for p in files)).hexdigest()[:16]


def harness_events(name: str, stdout: str) -> tuple[list[str], str]:
    """The MCP tool calls a harness's own event stream reports, and its final answer's text (kept only to look for the mark)."""
    calls, final = [], ""
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        text = json.dumps(event)
        item = event.get("item") if isinstance(event.get("item"), dict) else {}
        if name == "codex":
            if item.get("type") == "mcp_tool_call" and event.get("type") == "item.completed":
                calls.append(f"{item.get('server')}.{item.get('tool')}")
            if item.get("type") == "agent_message":
                final = str(item.get("text") or final)
        else:
            calls += [w for w in __import__("re").findall(r"mcp__code__[a-z_]+", text)]
            if isinstance(event.get("text"), str) and event.get("type") in ("final", "result", "message", "assistant"):
                final = event["text"]
    return calls, final


def one(name: str) -> dict:
    """One transfer and one run through ``name``, with what each side saw."""
    from aisdk.config_loader import gateway_config_from_dict
    from aisdk.core.gateway import read_ledger
    from aisdk.gateway import Gateway
    from aisdk.transfer import prepare, transfer_config_from_dict

    model, host, effort = RUNS[name]
    work = Path(tempfile.mkdtemp(prefix=f"transfer-{name}-", dir=Path.home() / ".cache"))
    project = make_project(work / "proj")
    before = digest(project)
    route = {"match": model, "hosts": [host], **({"body": {"reasoning": {"effort": effort}}} if effort else {})}
    gateway_config = gateway_config_from_dict({
        "listen": "127.0.0.1:0", "ledger": str(work / "ledger.jsonl"), "routes": [route], "observe": 1,
        "observe_output": {"sink": str(work / "observe.jsonl"), "preset": "aisdlc", "tags_from_headers": {"sid": "X-Run-Id"}}})
    try:
        with Gateway(gateway_config, environ={}) as gateway:
            result = prepare(transfer_config_from_dict({
                "source": {"path": str(project)}, "target": {"harness": name, "model": model, "effort": effort,
                                                            "home": str(work / "home")},
                "gateway": {"url": gateway.base_url, "headers": {"X-Run-Id": "${RUN_ID}"}}}), environ={})
            env = cr.child_env(os.environ)
            env.update(result.env, RUN_ID=f"transfer-{name}", PYTHONDONTWRITEBYTECODE="1")
            env["AISDK_GATEWAY_KEY"] = cr.PLACEHOLDER
            for var in ("NO_PROXY", "no_proxy"):
                env[var] = ",".join(x for x in (env.get(var, ""), "127.0.0.1", "localhost") if x)
            command = (["codex", "exec", "--json", "--skip-git-repo-check", "--ephemeral", "--sandbox", "workspace-write", "-m",
                        model, "-C", str(project), TASK] if name == "codex" else
                       ["dsh", "--profile", "headless", "--json", "--permission-mode", "workspace-write", "--approval-policy",
                        "never", TASK])
            started = time.monotonic()
            try:
                done = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=600,
                                      stdin=subprocess.DEVNULL)
                ended, stdout = f"exit {done.returncode}", done.stdout
            except subprocess.TimeoutExpired as late:
                ended = "timeout"
                stdout = late.stdout.decode("utf-8", "replace") if isinstance(late.stdout, bytes) else (late.stdout or "")
            seconds = time.monotonic() - started
        calls = read_ledger((work / "ledger.jsonl").read_text(encoding="utf-8").splitlines())
        records = [json.loads(line) for line in (work / "observe.jsonl").read_text(encoding="utf-8").splitlines()]
        harness_calls, final = harness_events(name, stdout)
        after = digest(project)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {
        "harness": name, "model": model, "host": host, "ended": ended, "seconds": round(seconds, 1),
        "transfer": {"files": list(result.files), "env": sorted(result.env), "warnings": list(result.warnings)},
        "project_unchanged": before == after,
        "harness_mcp_calls": harness_calls,
        "gateway_tools": [r["tool"] for r in records if r["table"] == "act_tool_calls"],
        "final_has_mark": MARK in final, "final_seen": bool(final.strip()),
        "calls": len(calls), "cost_usd": round(sum(c.cost_usd or 0 for c in calls), 9),
        "sids": sorted({r["sid"] for r in records}),
    }


def main() -> int:
    runs = [one(name) for name in RUNS]
    OUT.mkdir(parents=True, exist_ok=True)
    data = {"check": "a Claude Code project's kit transferred to Codex and dsh, used through the gateway", "mark": MARK,
            "runs": runs}
    (OUT / "results.json").write_text(cr.scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")
    for r in runs:
        print(f"{r['harness']}: {r['ended']} mcp={r['harness_mcp_calls']} gateway_tools={r['gateway_tools']} "
              f"mark={r['final_has_mark']} unchanged={r['project_unchanged']} calls={r['calls']} ${r['cost_usd']:.5f}", flush=True)
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    sys.path.insert(0, str(cr.REPO / "src"))
    sys.exit(main())
