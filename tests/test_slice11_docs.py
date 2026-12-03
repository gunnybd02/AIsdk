"""The slice 11 docs are true: links exist, the README's subagent configuration loads and builds (with the example's agent
files), the ADR's cost table adds up to the totals and ratios it states, and nothing looks like a key."""
import re
import tomllib
from pathlib import Path

from aisdk.config_loader import build_agent, config_from_dict
from aisdk.core import function_tool

REPO = Path(__file__).resolve().parents[1]
README = REPO / "README.md"
ADR = REPO / "docs" / "adr" / "0011-nhieu-agent.md"
TEXT = ADR.read_text(encoding="utf-8")


def money(cell):
    return float(re.search(r"\$(0,\d+)", cell).group(1).replace(",", "."))


def test_links_in_the_readme_and_the_adr_point_at_files_that_exist():
    for doc in (README, ADR):
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


def test_the_readme_subagent_configuration_loads_and_builds_with_the_example_files():
    block = next(b for b in re.findall(r"```toml\n(.*?)```", README.read_text(encoding="utf-8"), re.S) if "[[subagents]]" in b)
    data = {"model": "echo/demo", **tomllib.loads(block)}
    data["multiagent"]["agents_dir"] = str(REPO / "examples" / "agents")
    data["multiagent"]["tool_map"] = {"Read": "read", "Grep": "grep", "Glob": "glob"}
    data["multiagent"]["model_map"] = {"haiku": "echo/small"}
    config = config_from_dict(data)
    assert config.subagents[0].name == "pricer" and config.subagents[0].cache == "auto" and config.multiagent.max_parallel == 4

    @function_tool
    def price(item: str) -> str:
        """Price."""
        return "1"

    made = [price]
    for name in ("read", "grep", "glob"):
        def anything(path: str = "") -> str:
            """A stand-in."""
            return ""
        anything.__name__ = name
        made.append(function_tool(anything))
    agent = build_agent(config, tools=made)
    delegate = agent._runner._tools["delegate"]
    assert sorted(delegate.children) == ["pricer", "researcher", "reviewer"]


def test_the_adr_cost_table_adds_up_to_its_totals_and_ratios():
    rows = [line for line in TEXT.splitlines() if re.match(r"^\| (Claude Haiku|DeepSeek) \|", line)]
    assert len(rows) == 4
    totals = []
    for row in rows:
        cells = [c.strip() for c in row.strip("|").split("|")]
        calls = [money(c) for c in cells[2:6]]
        assert abs(sum(calls) - money(cells[6])) < 6e-7, row
        totals.append(sum(calls))
    claude_cached, claude_plain, deepseek_named, deepseek_new = totals
    assert f"**{str(round(claude_plain / claude_cached, 1)).replace('.', ',')} lần**" in TEXT
    assert f"**{str(round(deepseek_new / deepseek_named, 1)).replace('.', ',')} lần**" in TEXT
    first_cached, first_plain = money(rows[0].split("|")[3]), money(rows[1].split("|")[3])
    assert f"**{round((first_cached / first_plain - 1) * 100)}%**" in TEXT


def test_the_adr_gives_the_live_numbers_the_design_and_the_recommendations():
    for needle in ("$0,000356", "$0,000769", "7 units of coffee", "$0,001456", "$0,000232", "$0,001688", "75%", "90%",
                   "x-anthropic-billing-header", "`delegate`", "`Purse`", "`subagent:<name>`", "`cache = \"none\"`", "`tool_map`",
                   "`model_map`", "`inherit`", "--by agent", "Khuyến nghị để không nổ bill", "Đánh đổi", "handoff"):
        assert needle in TEXT, needle
    assert len(re.findall(r"^\d\. ", TEXT.split("## Khuyến nghị")[1].split("##")[0], re.M)) == 6


def test_the_readme_names_slice_11_problem_14_and_the_example():
    text = README.read_text(encoding="utf-8")
    for needle in ("Lát 1 đến 11", "Lát 11, nhiều agent", "12, 13, 14, 16", "examples/subagents.py", "0011-nhieu-agent.md",
                   "report --by agent"):
        assert needle in text, needle


def test_nothing_in_the_new_docs_or_files_looks_like_a_key():
    pattern = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}")
    for path in (README, ADR, REPO / "examples" / "subagents.py", REPO / "tests" / "live" / "test_subagents_live.py",
                 *(REPO / "examples" / "agents").glob("*.md")):
        assert not pattern.search(path.read_text(encoding="utf-8")), path
