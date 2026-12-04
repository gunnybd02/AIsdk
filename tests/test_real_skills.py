"""The skills shipped in examples/skills are loadable, small, and tell the truth about this repository: every path they name
exists, every anchor they promise is there, and the tools they tell a model to use are the tools the code server offers."""
import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from aisdk.contract.errors import ToolError
from aisdk.adapters.skills import MAX_SKILL_BYTES, discover_skills, parse_skill, skill_tools, skills_system

REPO = Path(__file__).resolve().parents[1]
SKILLS = REPO / "examples" / "skills"
SERVER = REPO / "tests" / "servers" / "codetools_server.py"
FILES = [SKILLS / "search-codebase" / "SKILL.md", SKILLS / "search-codebase" / "strategies.md",
         SKILLS / "answer-with-citations" / "SKILL.md"]


def run(coro):
    return asyncio.run(coro)


def tools():
    return {t.spec.name: t for t in skill_tools(discover_skills([SKILLS]))}


def test_both_skills_are_found_with_short_descriptions_and_a_listing_that_holds_no_instructions():
    skills = discover_skills([SKILLS])
    assert [s.name for s in skills] == ["answer-with-citations", "search-codebase"]
    assert all(20 <= len(s.description) <= 200 for s in skills)
    listing = skills_system(skills).text
    assert "- search-codebase:" in listing and "- answer-with-citations:" in listing
    assert "Method" not in listing and "Rules" not in listing and len(listing) < 700, "only names and descriptions are in the system text"


def test_each_skill_file_is_small_enough_to_load_whole():
    for file in FILES:
        assert 300 < file.stat().st_size < 4500 <= MAX_SKILL_BYTES, file


def test_load_skill_gives_the_instructions_and_names_the_extra_file_of_search_codebase():
    out = run(tools()["load_skill"].call({"name": "search-codebase"}))
    assert out.startswith("Skill search-codebase:") and "## Method" in out and "## Where things live" in out
    assert "strategies.md" in out.split("Other files in this skill")[1]
    cite = run(tools()["load_skill"].call({"name": "answer-with-citations"}))
    assert "**Summary**" in cite and "`path:line`" in cite and "Other files" not in cite


def test_the_extra_file_can_be_read_and_nothing_outside_the_skill_can():
    assert run(tools()["read_skill_file"].call({"name": "search-codebase", "path": "strategies.md"})).startswith("# Search recipes")
    for bad in ("../answer-with-citations/SKILL.md", "../../../README.md", "/etc/passwd", ".."):
        with pytest.raises(ToolError, match="not allowed"):
            run(tools()["read_skill_file"].call({"name": "search-codebase", "path": bad}))
    with pytest.raises(ToolError, match="no skill named"):
        run(tools()["load_skill"].call({"name": "no-such-skill"}))


def test_every_skill_file_parses_with_a_name_and_description():
    for file in (f for f in FILES if f.name == "SKILL.md"):
        name, description, body = parse_skill(file)
        assert name == file.parent.name and description and body


def named_paths():
    """Every `path` in backticks that looks like a path of this repository (a slash, and a file extension or a trailing slash)."""
    found = set()
    for file in FILES:
        for token in re.findall(r"`([^`\s]+)`", file.read_text(encoding="utf-8")):
            token = re.sub(r":\d+$", "", token)
            if "/" in token and re.match(r"^[A-Za-z0-9_./-]+$", token) and not token.startswith("path/"):
                found.add(token)
    return sorted(found)


def test_every_path_the_skills_name_exists_in_the_repository():
    paths = named_paths()
    assert len(paths) >= 12, paths
    missing = [p for p in paths if not (REPO / p.rstrip("/")).exists()]
    assert missing == [], f"the skills name paths that do not exist: {missing}"


def test_the_anchors_the_skill_promises_are_really_in_those_files():
    text = (SKILLS / "search-codebase" / "strategies.md").read_text(encoding="utf-8").split("## Anchors")[1]
    anchors = re.findall(r"- `([^`]+\.py)` defines `(\w+)`(?: and `(\w+)`)?", text)
    assert len(anchors) >= 7
    for path, first, second in anchors:
        source = (REPO / path).read_text(encoding="utf-8")
        for symbol in filter(None, (first, second)):
            assert re.search(rf"^\s*(?:async )?(?:def|class) {symbol}\b", source, re.M), f"{path} no longer defines {symbol}"


def test_the_tools_the_skills_tell_a_model_to_use_are_tools_the_code_server_offers():
    reply = subprocess.run([sys.executable, "-I", str(SERVER), str(REPO)], capture_output=True, text=True, timeout=30,
                           input='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n').stdout
    offered = {t["name"] for t in json.loads(reply)["result"]["tools"]}
    mentioned = set()
    for file in FILES:
        mentioned |= set(re.findall(r"`(grep|glob|ls|outline|read|bash|read_skill_file|load_skill)`", file.read_text(encoding="utf-8")))
    assert {"grep", "glob", "outline", "read"} <= mentioned
    assert (mentioned - {"read_skill_file", "load_skill"}) <= offered
    arguments = set(re.findall(r"`(output_mode|offset|limit|context|path|glob)`", " ".join(f.read_text(encoding="utf-8") for f in FILES)))
    grep_schema = next(t for t in json.loads(reply)["result"]["tools"] if t["name"] == "grep")["inputSchema"]["properties"]
    assert {"output_mode", "context", "path", "glob"} & arguments <= set(grep_schema)
    assert {"offset", "limit"} & arguments <= set(next(t for t in json.loads(reply)["result"]["tools"] if t["name"] == "read")["inputSchema"]["properties"])


def test_the_skills_follow_their_own_advice_about_citations():
    cite = (SKILLS / "answer-with-citations" / "SKILL.md").read_text(encoding="utf-8")
    assert "Never compute or guess" in cite and "Not verified" in cite and "300 words" in cite
