"""A durable run, offline. The model asks to send an email; the policy says a person must approve it, so the run PAUSES and
its process can end. A second agent (as if started later, in another process) lists the saved run and resumes it with the
person's answer. The work done before the pause (reading a file) is not done again.

Run it:  python examples/durable.py
"""
import tempfile
from pathlib import Path

from aisdk import build_agent, function_tool
from aisdk.contract import AgentConfig, DurableConfig, PolicyConfig, PolicyRule
from aisdk.testkit import FakeModel, text_response, tool_call_response

DONE = []  # what the tools really did, to show that nothing is done twice


@function_tool
def read_report(name: str) -> str:
    """Read a report."""
    DONE.append(f"read {name}")
    return f"{name}: sales are up 4%"


@function_tool
def send_email(to: str, body: str) -> str:
    """Send an email."""
    DONE.append(f"email to {to}")
    return f"sent to {to}"


def config(folder: str) -> AgentConfig:
    return AgentConfig(
        model="fake/demo", tools=(),
        durable=DurableConfig(dir=folder),
        policy=PolicyConfig(rules=(PolicyRule(tool="send_email", action="ask", reason="writes to a real person"),)),
    )


def main():
    with tempfile.TemporaryDirectory() as folder:
        first = FakeModel([tool_call_response(("read_report", {"name": "Q3"}),
                                              ("send_email", {"to": "ana@example.com", "body": "sales are up"}))])
        agent = build_agent(config(folder), providers=[first], tools=[read_report, send_email])
        paused = agent.run_sync("Read the Q3 report and email Ana the summary.")
        for item in paused.pending:
            print(f"paused: {item.call.name}({item.call.arguments}) waits for a person ({item.reason})")
        print(f"state:  {paused.stop}, saved in {Path(folder).name}/{paused.run_id}.json, tools done so far: {DONE}")

        # ... the process ends here; later, a new one starts ...
        second = FakeModel([text_response("I read the report and emailed Ana.")])
        later = build_agent(config(folder), providers=[second], tools=[read_report, send_email])
        import asyncio
        waiting = asyncio.run(later.runs("paused"))
        print(f"found:  {[(c.run_id, c.status) for c in waiting]}")
        call_id = waiting[0].pending[0].call.id
        done = asyncio.run(later.resume(waiting[0].run_id, decisions={call_id: True}))  # the person said yes
        print(f"resume: {done.stop}, {done.text!r}, steps {done.steps}")
        print(f"tools:  {DONE}   (the report was read once, the email sent once)")
        return done


if __name__ == "__main__":
    main()
