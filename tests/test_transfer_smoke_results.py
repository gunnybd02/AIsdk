"""The live check of transfer holds together: Codex and the DeepSeek harness, each given a sample project's kit, called the
transferred MCP server's tools (seen in the harness's own events, and for dsh in the gateway's records too), ended their
answer as the transferred skill says, and left the project untouched; no key is kept."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import transfer_smoke as smoke  # noqa: E402

RAW = (smoke.OUT / "results.json").read_text(encoding="utf-8")
DATA = json.loads(RAW)
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")
TOOLS = {"bash", "glob", "grep", "ls", "outline", "read"}  # the codetools server's tools


def test_one_run_per_harness_each_finished_and_left_the_project_untouched():
    assert [r["harness"] for r in DATA["runs"]] == list(smoke.RUNS) and DATA["mark"] == smoke.MARK
    for r in DATA["runs"]:
        assert r["ended"] == "exit 0" and r["project_unchanged"] and r["calls"] >= 2 and r["cost_usd"] > 0
        assert r["sids"] == [f"transfer-{r['harness']}"], "the run named itself to the gateway by header"


def test_each_harness_called_the_transferred_mcp_server():
    codex, dsh = DATA["runs"]
    assert codex["harness_mcp_calls"] and all(c.split(".")[0] == "code" and c.split(".")[1] in TOOLS for c in codex["harness_mcp_calls"])
    assert dsh["harness_mcp_calls"] and {c.removeprefix("mcp__code__") for c in dsh["harness_mcp_calls"]} <= TOOLS
    assert any(t.startswith("mcp__code__") for t in dsh["gateway_tools"]), "dsh's model asked for the server's tools directly"
    assert "skill" in dsh["gateway_tools"], "dsh loaded the transferred skill"


def test_each_answer_ends_as_the_transferred_skill_says():
    assert all(r["final_seen"] and r["final_has_mark"] for r in DATA["runs"])


def test_the_transfer_wrote_what_each_harness_reads():
    codex, dsh = DATA["runs"]
    assert codex["transfer"]["files"] == ["AGENTS.md", "config.toml", "skills/answer-format"] and "CODEX_HOME" in codex["transfer"]["env"]
    assert "profiles/headless/cordis.patch.yml" in dsh["transfer"]["files"] and "skills/answer-format" in dsh["transfer"]["files"]
    assert "DSH_HOME" in dsh["transfer"]["env"]


def test_no_key_is_kept():
    assert not KEY.search(RAW)
