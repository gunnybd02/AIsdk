"""Several agents, offline. A parent gives two parts of a task to two children at once; the children are defined in Claude Code's
own format (``examples/agents/*.md``; copy them to ``.claude/agents/`` and Claude Code uses them as they are). Scripted models stand in for the network:
the numbers are made up, the accounting is real. What the children spend is in the parent's usage and budget.

The researcher's file says ``model: inherit``, so it runs on the parent's model (one scripted model answers both, in order: the
parent waits while its children work). The reviewer's says ``model: haiku``; ``model_map`` says which model that is here.

With real models, drop ``providers=`` and map the aliases to models you have a key for, for example
``model_map = {"haiku": "openrouter/anthropic/claude-haiku-5.5"}``.

Run it:  python examples/subagents.py
"""
from pathlib import Path

from aisdk.config_loader import build_agent, config_from_dict
from aisdk.contract import Usage
from aisdk.core import function_tool
from aisdk.testkit import FakeModel, text_response, tool_call_response

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


@function_tool
def read(path: str) -> str:
    """Read a file of the project."""
    return (ROOT / path).read_text(encoding="utf-8")[:2000]


@function_tool
def grep(pattern: str) -> str:
    """Find the lines of the project's source that contain a text."""
    hits = [f"{file.relative_to(ROOT)}:{number}: {line.strip()}"
            for file in sorted((ROOT / "src").rglob("*.py"))
            for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1) if pattern in line]
    return "\n".join(hits[:20]) or "no match"


@function_tool
def glob(pattern: str) -> str:
    """List the project's files that match a pattern."""
    return "\n".join(str(p.relative_to(ROOT)) for p in sorted(ROOT.glob(pattern))[:50])


def cost(usd):
    return Usage(input_tokens=1200, output_tokens=80, cost_usd=usd)


def main():
    planner = FakeModel([
        tool_call_response(("delegate", {"agent": "researcher", "task": "Where is the pure loop of the agent defined?"}),
                           ("delegate", {"agent": "reviewer", "task": "Review the budget check.",
                                         "context": "The file is src/aisdk/core/budget.py."}), usage=cost(0.0004)),
        tool_call_response(("grep", {"pattern": "def step("}), usage=cost(0.0002)),  # the researcher's first call
        text_response("step() is the pure loop.", usage=cost(0.0002)),  # the researcher's answer
        text_response("The pure loop is step() in src/aisdk/core/loop.py; the reviewer found nothing serious.", usage=cost(0.0005)),
    ], provider_id="boss")
    small = FakeModel([text_response("Nothing that would go wrong.", usage=cost(0.0001))], provider_id="small")
    config = config_from_dict({
        "model": "boss/planner",
        "budget": {"max_usd": 0.05},
        "multiagent": {"agents_dir": str(HERE / "agents"), "tool_map": {"Read": "read", "Grep": "grep", "Glob": "glob"},
                       "model_map": {"haiku": "small/haiku"}},
    })
    agent = build_agent(config, providers=[planner, small], tools=[read, grep, glob])
    result = agent.run_sync("Where is the agent's loop, and is the budget check sound?")
    for event in result.events:
        if event.type == "subagent_finished":
            print(f"{event.name}: {event.stop}, {event.steps} call(s), ${event.usage.cost_usd:.4f}")
    print(f"answer: {result.text}")
    print(f"whole run, children included: ${result.usage.cost_usd:.4f} (budget $0.05)")
    return result


if __name__ == "__main__":
    main()
