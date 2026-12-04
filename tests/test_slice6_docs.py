"""The slice 6 docs point at real files, and the configuration the README shows really builds: it parses, its code server starts from the
repository root, its skills load, and its policy refuses the filesystem server's writing tools."""
import asyncio
import re
import tomllib
from pathlib import Path

from aisdk.adapters.mcp import McpServer
from aisdk.config_loader import config_from_dict
from aisdk.core.policy import Policy
from aisdk.adapters.skills import discover_skills
from aisdk.contract import ToolCallPart

REPO = Path(__file__).resolve().parents[1]
README = REPO / "README.md"
ADR = REPO / "docs" / "adr" / "0006-mcp-that-skills-that-chi-phi.md"


def readme_config() -> dict:
    blocks = re.findall(r"```toml\n(.*?)```", README.read_text(encoding="utf-8"), re.S)
    block = next(b for b in blocks if 'name = "fs"' in b and 'name = "code"' in b)
    return tomllib.loads('model = "echo/demo"\n' + block)


def test_relative_links_in_the_readme_and_the_new_adr_point_at_files_that_exist():
    for doc in (README, ADR):
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


def test_the_readme_configuration_parses_and_names_files_that_exist():
    data = readme_config()
    config = config_from_dict(data)
    assert [s.name for s in config.mcp] == ["fs", "code"] and config.instructions.skills == ("examples/skills",)
    server_file = config.mcp[1].command[-2]
    assert (REPO / server_file).is_file() and (REPO / config.instructions.skills[0]).is_dir()
    assert "@modelcontextprotocol/server-filesystem" in config.mcp[0].command


def test_the_readme_code_server_starts_from_the_repository_root_and_the_skills_load_from_there(monkeypatch):
    monkeypatch.chdir(REPO)
    config = config_from_dict(readme_config())
    server = McpServer(config.mcp[1])

    async def go():
        await server.start()
        try:
            return sorted(t.spec.name for t in server.tools()), await server.call_tool("grep", {"pattern": "^def step", "path": "src/aisdk/core"})
        finally:
            await server.close()

    names, found = asyncio.run(go())
    assert names == ["code__bash", "code__glob", "code__grep", "code__ls", "code__outline", "code__read"]
    assert found == "src/aisdk/core/loop.py"
    assert [s.name for s in discover_skills(config.instructions.skills)] == ["answer-with-citations", "search-codebase"]


def test_the_readme_policy_refuses_the_writing_tool_it_names():
    policy = Policy(config_from_dict(readme_config()).policy)
    assert policy.decide(ToolCallPart(id="1", name="fs__write_file", arguments={})).action == "deny"
    assert policy.decide(ToolCallPart(id="2", name="fs__read_text_file", arguments={})).action == "allow"


def test_the_readme_lists_the_new_adr_skills_and_the_live_command():
    text = README.read_text(encoding="utf-8")
    for needle in ("0006-mcp-that-skills-that-chi-phi.md", "examples/skills", "tests/servers/codetools_server.py", "AISDK_LIVE=1",
                   "test_agent_loop_search_live.py", "@modelcontextprotocol/server-filesystem", "Lát 6, MCP thật và skills thật"):
        assert needle in text, needle


def test_the_adr_gives_its_numbers_findings_and_limits():
    text = ADR.read_text(encoding="utf-8")
    for needle in ("Kết quả thật", "Đánh đổi", "$0,0144", "0,001480", "0,002291", "45/45", "33/33", "max_tokens", "node_modules",
                   "get_closest_marker", "stop=\"completed\"", "search_files", "28 test đỏ"):
        assert needle in text, needle
    rows = [line for line in text.splitlines() if re.match(r"^\| (Không skill|Có skill|\|)", line) or re.match(r"^\| \| \d \|", line)]
    assert len(rows) >= 9, "the table has the nine runs"


def test_the_nine_costs_in_the_adr_add_up_to_the_total_it_states():
    costs = [float(c.replace(",", ".")) for c in re.findall(r"\$(0,00\d{4})", ADR.read_text(encoding="utf-8").split("Trung bình")[0])]
    assert len(costs) == 9
    assert abs(sum(costs) - 0.014435) < 1e-9 and "$0,0144" in ADR.read_text(encoding="utf-8")


def test_nothing_in_the_new_docs_or_files_looks_like_a_key():
    pattern = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}")
    for path in (README, ADR, REPO / "tests" / "live" / "test_agent_loop_search_live.py", REPO / "tests" / "live" / "test_mcp_real_live.py",
                 REPO / "tests" / "servers" / "codetools_server.py", *(REPO / "examples" / "skills").rglob("*.md")):
        assert not pattern.search(path.read_text(encoding="utf-8")), path
