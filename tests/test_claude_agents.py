"""Claude Code's subagent files read as AIsdk subagents, [[subagents]] and agents_dir in the configuration, and the example."""
import runpy
from pathlib import Path

import pytest

from aisdk.config_loader import build_agent, config_from_dict
from aisdk.contract.errors import ConfigError
from aisdk.core import function_tool
from aisdk.adapters.claude_agents import load_claude_agents, parse_front_matter, subagent_from_file
from aisdk.testkit import FakeModel, text_response, tool_call_response

REPO = Path(__file__).resolve().parents[1]
EXAMPLES = REPO / "examples" / "agents"


def write(folder, name, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return folder / name


def test_the_front_matter_reads_values_quotes_and_three_list_forms():
    keys, body = parse_front_matter('---\nname: "a"\ndescription: \'b: c\'\ntools: [Read, "Grep"]\n# a comment\n---\nBody\n\nmore\n')
    assert keys == {"name": "a", "description": "b: c", "tools": ["Read", "Grep"]} and body == "Body\n\nmore"
    keys, _ = parse_front_matter("---\nname: a\ntools:\n  - Read\n  - Glob\n---\n")
    assert keys["tools"] == ["Read", "Glob"]


@pytest.mark.parametrize("text,error", [("name: a\n", "starts with a ---"), ("---\nname: a\n", "no closing"),
                                        ("---\nname a\n---\n", "not a key: value")])
def test_a_broken_front_matter_says_where(text, error):
    with pytest.raises(ConfigError, match=error):
        parse_front_matter(text, "x.md")


def test_the_example_files_become_subagents_with_mapped_tools_and_models():
    found, warnings = load_claude_agents(EXAMPLES, tool_map={"Read": "read", "Grep": "grep", "Glob": "glob"},
                                         model_map={"haiku": "openrouter/anthropic/claude-haiku-5.5"})
    by_name = {c.name: c for c in found}
    assert sorted(by_name) == ["researcher", "reviewer"]
    assert by_name["researcher"].tools == ("read", "grep", "glob") and by_name["researcher"].model is None, "inherit: the parent's"
    assert by_name["reviewer"].tools == ("read", "grep") and by_name["reviewer"].model == "openrouter/anthropic/claude-haiku-5.5"
    assert by_name["reviewer"].system.startswith("You review code.") and by_name["reviewer"].source.endswith("reviewer.md")
    assert warnings == [f"{EXAMPLES / 'reviewer.md'}: color is not used by AIsdk"]


def test_no_tools_line_means_every_tool_of_the_parent_and_a_model_string_is_kept(tmp_path):
    file = write(tmp_path, "all.md", "---\nname: all\ndescription: d\nmodel: openrouter/deepseek/x\n---\nGo.\n")
    config, _ = subagent_from_file(file)
    assert config.tools == ("*",) and config.model == "openrouter/deepseek/x"


@pytest.mark.parametrize("text,error", [
    ("---\ndescription: d\n---\n", "name is needed"), ("---\nname: a\n---\n", "description is needed"),
    ("---\nname: a\ndescription: d\nmodel: sonnet\n---\n", "model_map"), ("---\nname: Bad Name\ndescription: d\n---\n", "name"),
])
def test_wrong_files_are_config_errors_naming_the_file(tmp_path, text, error):
    file = write(tmp_path, "x.md", text)
    with pytest.raises(ConfigError, match=error) as failed:
        subagent_from_file(file)
    assert "x.md" in str(failed.value)


def test_a_missing_folder_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="no folder of subagents"):
        load_claude_agents(tmp_path / "nowhere")


# ---------------------------------------------------------------- from the configuration


@function_tool
def lookup(q: str) -> str:
    """Look something up."""
    return f"found {q}"


def test_subagents_from_the_configuration_and_from_files_are_built_together(tmp_path):
    write(tmp_path / "agents", "checker.md", "---\nname: checker\ndescription: checks\ntools: Lookup\nmodel: small\n---\nCheck.\n")
    parent = FakeModel([tool_call_response(("delegate", {"agent": "checker", "task": "check x"}),
                                           ("delegate", {"agent": "writer", "task": "write y"})), text_response("done")],
                       provider_id="boss")
    small = FakeModel([tool_call_response(("lookup", {"q": "x"})), text_response("x is fine")], provider_id="small")
    config = config_from_dict({"model": "boss/x", "subagents": [{"name": "writer", "description": "writes", "model": "boss/x"}],
                               "multiagent": {"agents_dir": str(tmp_path / "agents"), "tool_map": {"Lookup": "lookup"},
                                              "model_map": {"small": "small/model"}}})
    parent._script.insert(1, text_response("y written"))  # the writer runs on the parent's model, before the parent's last call
    agent = build_agent(config, providers=[parent, small], tools=[lookup])
    result = agent.run_sync("go")
    assert result.text == "done" and sorted(e.name for e in result.events if e.type == "subagent_finished") == ["checker", "writer"]
    assert [t.name for t in small.requests[0].tools] == ["lookup"] and small.requests[0].system[0].text == "Check."


def test_a_child_in_both_places_and_a_child_with_an_unknown_tool_are_config_errors(tmp_path):
    write(tmp_path / "agents", "dup.md", "---\nname: dup\ndescription: d\ntools: lookup\n---\nx\n")
    both = {"model": "echo/demo", "subagents": [{"name": "dup", "description": "d"}], "multiagent": {"agents_dir": str(tmp_path / "agents")}}
    with pytest.raises(ConfigError, match="both in"):
        build_agent(config_from_dict(both))
    unknown = {"model": "echo/demo", "multiagent": {"agents_dir": str(tmp_path / "agents")}}
    with pytest.raises(ConfigError, match="no tool named lookup"):
        build_agent(config_from_dict(unknown))
    assert build_agent(config_from_dict(unknown), tools=[lookup]) is not None


def test_the_example_runs_offline_and_counts_the_children(capsys):
    result = runpy.run_path(str(REPO / "examples" / "subagents.py"))["main"]()
    out = capsys.readouterr().out
    assert result.stop == "completed" and result.usage.cost_usd == pytest.approx(0.0014)
    assert "researcher: completed, 2 call(s), $0.0004" in out and "reviewer: completed, 1 call(s), $0.0001" in out
