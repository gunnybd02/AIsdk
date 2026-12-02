"""Policy and approval, offline. A scripted model asks for three tools; the policy allows one, refuses one and asks a
person about the third. Here the "person" is a scripted approver that says yes; in a program it is any object with an
``ask`` method, and ``aisdk run`` asks at the terminal.

Run it:  python examples/policy.py
"""
from aisdk import PolicyConfig, PolicyRule, build_agent, function_tool
from aisdk.contract import AgentConfig
from aisdk.testkit import FakeModel, text_response, tool_call_response
from aisdk.testkit.approvers import ScriptedApprover

CONFIG = AgentConfig(
    model="fake/demo",
    policy=PolicyConfig(
        rules=(
            PolicyRule(tool="read_file", action="allow"),
            PolicyRule(tool="delete_file", action="deny", reason="files are never deleted by the agent"),
            PolicyRule(tool="send_email", action="ask", reason="sends a message to a real person"),
        ),
        default="deny",
    ),
)


@function_tool
def read_file(path: str) -> str:
    """Read a text file."""
    return f"(contents of {path}, with the key sk-ant-api03-{'x' * 24} left in it)"


@function_tool
def delete_file(path: str) -> str:
    """Delete a file."""
    return f"deleted {path}"


@function_tool
def send_email(to: str, body: str) -> str:
    """Send an email."""
    return f"sent to {to}"


def main():
    model = FakeModel([
        tool_call_response(("read_file", {"path": "notes.txt"}), ("delete_file", {"path": "notes.txt"}),
                           ("send_email", {"to": "ana@example.com", "body": "done"})),
        text_response("I read the notes and sent the email; deleting was refused."),
    ])
    approver = ScriptedApprover([True])
    agent = build_agent(CONFIG, providers=[model], tools=[read_file, delete_file, send_email], approver=approver)
    result = agent.run_sync("Read notes.txt, delete it, and email Ana.")
    for event in result.events:
        if event.type == "policy_decided":
            print(f"policy:   {event.name} -> {event.action}" + (f" ({event.reason})" if event.reason else ""))
        elif event.type == "approval_decided":
            print(f"approval: {event.name} {'approved' if event.approved else 'refused'} by {event.by}")
    for part in model.requests[1].messages[2].content:
        print(f"model saw: {part.content}" + ("   [error]" if part.is_error else ""))
    print(result.text)
    return result


if __name__ == "__main__":
    main()
