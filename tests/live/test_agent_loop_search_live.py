"""A real research task on a real model, with real tools, real skills and a cost report.

The model (DeepSeek through OpenRouter) is asked to explain how the agent loop of THIS repository works. It gets two MCP servers
(the filesystem server of the MCP project, started with ``npx``, and our own code tools server with ripgrep), a policy that lets it
only read, and, in two of the three runs, the two skills of ``examples/skills``. The run is then turned into a cost table and its
answer is checked: do the ``path:line`` citations point at lines that exist, and did the repository stay as it was?

    AISDK_LIVE=1 python -m pytest tests/live/test_agent_loop_search_live.py -q -s

The first tests (no live mark) check the report itself on a scripted run, so the numbers a live run prints can be trusted.
"""
import asyncio
import hashlib
import os
import shutil
from pathlib import Path

import pytest

from aisdk import Agent
from aisdk.config_loader import config_from_dict, open_agent
from aisdk.contract import Usage
from aisdk.core.tools import function_tool
from aisdk.testkit import FakeModel, text_response, tool_call_response
from conftest import HOSTS, MODEL
from costreport import citations, summarize

REPO = Path(__file__).resolve().parents[2]
CODE_SERVER = REPO / "tests" / "servers" / "codetools_server.py"
WRITE_TOOLS = ("write_file", "edit_file", "move_file", "create_directory")
MAX_USD = 0.05
QUESTION = ("Explain how the agent loop works in this codebase: how a run starts, how each step decides what to do next, how tool "
            "calls are run, and how a run ends (including the budget and cancellation). Name the files and functions involved.")
SYSTEM = (f"You are a careful code assistant. The repository is at {REPO}. You can only read it. Use the tools to find the answer "
          "and do not guess. Be economical: do not read files you do not need, and stop as soon as you can answer.")


def run(coro):
    return asyncio.run(coro)


# --- the report itself, on a scripted run (no network) ----------------------------------------------------------------
def scripted_result():
    model = FakeModel([
        tool_call_response(("read", {"path": "a"}), ("read", {"path": "b"}),
                           usage=Usage(input_tokens=1000, output_tokens=50, cache_read_tokens=0, cost_usd=0.001)),
        tool_call_response(("grep", {"pattern": "x"}), usage=Usage(input_tokens=1200, output_tokens=40, cache_read_tokens=900, cost_usd=0.0004)),
        text_response("Summary: it loops. Flow: 1. `src/aisdk/core/loop.py:120` defines step; see src/aisdk/core/runner.py:219-230 and "
                      "src/aisdk/core/loop.py:120 again, plus src/aisdk/core/loop.py:99999, nope/missing.py:1 and README.md:1.",
                      usage=Usage(input_tokens=1500, output_tokens=120, cache_read_tokens=1200, cost_usd=0.0005))])

    @function_tool
    def read(path: str) -> str:
        """Read."""
        if path == "b":
            raise ValueError("no such file")
        return "contents"

    @function_tool
    def grep(pattern: str) -> str:
        """Grep."""
        return "hit"

    return Agent(model="fake/x", providers=[model], tools=[read, grep]).run_sync("go")


def test_the_report_has_one_row_per_model_call_with_its_tokens_cache_cost_and_tools():
    report = summarize(scripted_result(), REPO)
    assert [(s.number, s.input_tokens, s.output_tokens, s.cache_read_tokens, s.cost_usd) for s in report.steps] == [
        (1, 1000, 50, 0, 0.001), (2, 1200, 40, 900, 0.0004), (3, 1500, 120, 1200, 0.0005)]
    assert [s.tools for s in report.steps] == [("read", "read"), ("grep",), ()]
    assert report.tool_counts == {"read": 2, "grep": 1} and report.tool_calls == 3 and report.tool_errors == 1
    assert (report.input_tokens, report.output_tokens, report.cache_read_tokens) == (3700, 210, 2100)
    assert report.cost_usd == pytest.approx(0.0019) and report.cache_hit_rate == pytest.approx(2100 / 3700) and report.stop == "completed"
    assert report.seconds >= 0 and report.answer_words > 10


def test_citations_count_once_each_and_only_real_lines_are_valid():
    found = citations("see `src/aisdk/core/loop.py:120`, src/aisdk/core/runner.py:219-230, src/aisdk/core/loop.py:120 again, "
                      "src/aisdk/core/loop.py:99999, nope/missing.py:1, README.md:1 and ../../etc/passwd:1", REPO)
    assert [(c.path, c.line, c.valid) for c in found] == [
        ("src/aisdk/core/loop.py", 120, True), ("src/aisdk/core/runner.py", 219, True), ("src/aisdk/core/loop.py", 99999, False),
        ("nope/missing.py", 1, False), ("README.md", 1, True)], \
        "a repeat counts once, a range counts its first line, a path with no file type is not a citation"


def test_a_bare_file_name_counts_when_it_is_unique_and_a_blank_line_does_not():
    found = {(c.path, c.line): c for c in citations("budget.py:24, budget.py:2, loop.py:21, loop.py:9999, __init__.py:1", REPO)}
    assert found[("budget.py", 24)].valid and not found[("budget.py", 24)].exact, "unique name: found under src/aisdk/core"
    assert not found[("budget.py", 2)].valid, "line 2 of budget.py is blank"
    assert found[("loop.py", 21)].valid and not found[("loop.py", 9999)].valid
    assert not found[("__init__.py", 1)].valid, "many files are called __init__.py: the name does not say which"


def test_the_rendered_table_shows_every_row_the_totals_the_tools_and_the_citation_accuracy():
    text = summarize(scripted_result(), REPO).render("scripted")
    assert text.startswith("== scripted ==") and "   1    1000     50       0  0.001000" in text
    assert "total: 3 model calls, 3 tool calls (1 errors)" in text and "cost $0.001900" in text and "cache hit 57%" in text
    assert "tools: read x2, grep x1" in text and "citations: 3/5 point at a real line" in text


def test_a_report_of_a_run_with_no_cost_no_tools_and_no_citations_is_still_readable():
    result = Agent(model="fake/x", providers=[FakeModel([text_response("plain answer")])]).run_sync("hi")
    report = summarize(result, REPO)
    assert report.citation_accuracy is None and report.tool_calls == 0 and report.cache_hit_rate == 0.0
    assert "no citations" in report.render("plain") and "tools: -" in report.render("plain")


# --- the real runs ----------------------------------------------------------------------------------------------------
def tree_hash() -> str:
    """A hash of every source, test and doc file, to prove the model changed nothing."""
    digest = hashlib.sha256()
    for folder in ("src", "tests", "docs", "examples"):
        for path in sorted((REPO / folder).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and ".pyc" not in path.name:
                digest.update(path.relative_to(REPO).as_posix().encode() + path.read_bytes())
    digest.update((REPO / "README.md").read_bytes())
    return digest.hexdigest()


def live_config(host: str, skills: bool):
    deny = [{"tool": f"fs__{name}", "action": "deny", "reason": "this agent only reads the repository"} for name in WRITE_TOOLS]
    config = {
        "model": MODEL, "system": SYSTEM, "max_tokens": 3000, "budget": {"max_steps": 25, "max_usd": MAX_USD},
        "provider_options": {"openrouter": {"only": [HOSTS[host]], "allow_fallbacks": False}},
        "policy": {"rules": deny, "default": "allow"},
        "mcp": [{"name": "fs", "command": ["npx", "-y", "@modelcontextprotocol/server-filesystem", str(REPO)], "timeout_s": 120},
                {"name": "code", "command": ["python3", "-I", str(CODE_SERVER), str(REPO)], "timeout_s": 60}],
    }
    if skills:
        config["instructions"] = {"skills": [str(REPO / "examples" / "skills")]}
    return config_from_dict(config)


_CACHE: dict = {}


def research(name: str, host: str, skills: bool):
    """Run the research task once per name and keep the result: three real runs cost a few cents, not more."""
    if name not in _CACHE:
        os.environ.setdefault("OPENROUTER_API_KEY", "proxy-injected")
        before = tree_hash()

        async def go():
            async with open_agent(live_config(host, skills)) as agent:
                return await agent.run(QUESTION)

        result = run(go())
        _CACHE[name] = (result, summarize(result, REPO), before == tree_hash())
        print("\n" + _CACHE[name][1].render(name))
        print("answer:\n" + result.text + "\n")
    return _CACHE[name]


live = pytest.mark.live
needs_npx = pytest.mark.skipif(shutil.which("npx") is None, reason="needs Node with npx")
RUNS = [("no-skills-sail", "sail", False), ("skills-sail", "sail", True), ("skills-deepinfra", "deepinfra", True)]


@live
@needs_npx
@pytest.mark.parametrize("name, host, skills", RUNS)
def test_the_model_researches_the_agent_loop_within_the_budget_and_cites_lines_that_exist(name, host, skills, report):
    result, summary, unchanged = research(name, host, skills)
    assert result.stop == "completed", f"{result.stop}: {result.error}"
    assert summary.cost_usd is not None and 0 < summary.cost_usd < MAX_USD and len(summary.steps) <= 25
    assert summary.tool_calls >= 2, "it must look at the code, not answer from memory"
    assert {"code__grep", "code__read", "fs__read_text_file"} & set(summary.tool_counts), summary.tool_counts
    if skills:  # the skills ask for under 300 words; without them the same model wrote 900+ words and ran into max_tokens (see the ADR)
        assert not summary.truncated, "the answer was cut at max_tokens"
    assert "loop.py" in result.text and "runner" in result.text.lower() and result.text.count("\n") >= 2
    assert unchanged, "the repository changed during a read-only run"
    if skills:  # the skill asks for citations; what a run does with that asks is reported below, and compared across runs
        assert len(summary.citations) >= 3, "a run with the skills must cite lines"
    report(run=name, answer_cut_at_max_tokens=summary.truncated, words=summary.answer_words, calls=len(summary.steps),
           tool_calls=summary.tool_calls, cost=round(summary.cost_usd, 6),
           cache=f"{(summary.cache_hit_rate or 0):.0%}", citations=f"{sum(c.valid for c in summary.citations)}/{len(summary.citations)}",
           seconds=round(summary.seconds, 1))


@live
@needs_npx
def test_the_skills_were_loaded_in_the_runs_that_had_them_and_at_least_one_followed_them_closely(report):
    followed = {}
    for name in ("skills-sail", "skills-deepinfra"):
        result, summary, _ = research(name, "sail" if name.endswith("sail") else "deepinfra", True)
        assert "load_skill" in summary.tool_counts, f"{name}: the model never loaded a skill: {summary.tool_counts}"
        followed[name] = ("Summary" in result.text and "Flow" in result.text, round(summary.citation_accuracy or 0, 2))
    result, summary, _ = research("no-skills-sail", "sail", False)
    assert "load_skill" not in summary.tool_counts, "without skills there is no skill to load"
    report(followed_the_format_and_citation_accuracy=followed)
    # a model's habits differ between hosts of the same model (see the ADR): the claim is that the skills CAN steer it, so one run must
    assert any(shape and accuracy >= 0.9 for shape, accuracy in followed.values()), followed


@live
@needs_npx
def test_no_writing_tool_ran_in_any_run_because_the_policy_refused_them(report):
    for name, host, skills in RUNS:
        result, summary, unchanged = research(name, host, skills)
        assert unchanged
        for event in result.events:
            if event.type == "tool_returned" and event.name.split("__")[-1] in WRITE_TOOLS:
                assert event.is_error, f"{name}: {event.name} ran"
        asked = [n for n in summary.tool_counts if n.split("__")[-1] in WRITE_TOOLS]
        report(run=name, write_attempts=asked)


@live
@needs_npx
def test_comparison_of_the_three_runs_with_and_without_skills_and_on_two_hosts(report):
    rows = {name: research(name, host, skills)[1] for name, host, skills in RUNS}
    print("\n== comparison ==")
    print(f"{'run':<18} {'calls':>5} {'tools':>5} {'in':>7} {'out':>6} {'cache':>6} {'cost $':>9} {'cites ok':>9}")
    for name, s in rows.items():
        ok = f"{sum(c.valid for c in s.citations)}/{len(s.citations)}"
        print(f"{name:<18} {len(s.steps):>5} {s.tool_calls:>5} {s.input_tokens:>7} {s.output_tokens:>6} {(s.cache_hit_rate or 0):>6.0%} "
              f"{s.cost_usd:>9.6f} {ok:>9}")
    total = sum(s.cost_usd for s in rows.values())
    print(f"all three runs together: ${total:.6f}")
    assert total < 3 * MAX_USD
    report(total_cost=round(total, 6), cheapest=min(rows, key=lambda n: rows[n].cost_usd))
