"""The smallest agent that uses a tool. It runs with no key and no network, because the model is a scripted fake.

    python examples/hello.py

To run it for real, take the fake out and write the model as ``anthropic/claude-sonnet-5-5`` in ``aisdk.toml``
(``aisdk init`` writes one), then build the agent with ``aisdk.build_agent(aisdk.load_config("aisdk.toml"))``.
"""
from aisdk import Agent, Budget, function_tool
from aisdk.testkit import FakeModel, text_response, tool_call_response


@function_tool
def add(a: int, b: int) -> int:
    """Add two whole numbers."""
    return a + b


def main():
    # Stands in for a real model: first it asks for the tool, then it answers with the result.
    model = FakeModel([
        tool_call_response(("add", {"a": 2, "b": 3})),
        text_response("The sum is 5."),
    ])
    agent = Agent(model="fake/demo", providers=[model], tools=[add], budget=Budget(max_steps=5))
    result = agent.run_sync("What is 2 + 3?")
    print(result.text)
    print(f"steps: {result.steps}, tokens: {result.usage.total_tokens}, stopped: {result.stop}")
    return result


if __name__ == "__main__":
    main()
