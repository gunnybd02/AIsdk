"""The tool policy: deny, first match wins, conditions on arguments, ask without an approver."""
import asyncio

from aisdk.contract import PolicyConfig, PolicyRule, ToolCallPart
from aisdk.core import Agent, function_tool
from aisdk.core.policy import Policy, policy_middleware
from aisdk.testkit import FakeModel, text_response, tool_call_response


def call(name, **arguments):
    return ToolCallPart(id="c1", name=name, arguments=arguments)


def make_agent(config, model_script, ask=None):
    runs = []

    @function_tool
    def shell(cmd: str) -> str:
        """Run a command."""
        runs.append(("shell", cmd))
        return f"ran {cmd}"

    @function_tool
    def read(path: str) -> str:
        """Read a file."""
        runs.append(("read", path))
        return f"content of {path}"

    model = FakeModel(model_script)
    agent = Agent(model="fake/x", providers=[model], tools=[shell, read],
                  tool_middleware=[policy_middleware(config, ask)])
    return agent, model, runs


def test_a_denied_tool_does_not_run_and_the_model_reads_the_rule_and_the_reason():
    config = PolicyConfig(rules=(PolicyRule(tool="shell", action="deny", reason="no shell here", name="no-shell"),))
    agent, model, runs = make_agent(config, [tool_call_response(("shell", {"cmd": "ls"})), text_response("ok")])
    result = agent.run_sync("go")
    assert runs == [], "the tool never ran"
    assert result.stop == "completed"
    answer = model.requests[1].messages[2].content[0]
    assert answer.is_error is True
    assert "shell is denied by policy (no-shell): no shell here" in answer.content
    decided = [e for e in result.events if e.type == "policy_decided"]
    assert [(e.name, e.action, e.rule) for e in decided] == [("shell", "deny", "no-shell")]


def test_the_first_matching_rule_wins_by_name_pattern_and_argument_conditions():
    config = PolicyConfig(rules=(
        PolicyRule(tool="shell", action="deny", when={"cmd": "rm *"}),
        PolicyRule(tool="shell", action="allow", when={"cmd": "ls*"}),
        PolicyRule(tool="s*", action="deny", reason="other shell"),
        PolicyRule(tool="*", action="allow", name="rest"),
    ))
    policy = Policy(config)
    assert policy.decide(call("shell", cmd="rm -rf /")).action == "deny"
    assert policy.decide(call("shell", cmd="rm -rf /")).rule == "rule 1"
    assert policy.decide(call("shell", cmd="ls -la")).action == "allow"
    assert policy.decide(call("shell", cmd="ls -la")).rule == "rule 2"
    other = policy.decide(call("shell", cmd="whoami"))
    assert (other.action, other.rule, other.reason) == ("deny", "rule 3", "other shell")
    assert policy.decide(call("shell")).action == "deny", "a condition on a missing argument does not match"
    assert policy.decide(call("read", path="a")).rule == "rest"


def test_with_no_matching_rule_the_default_decides_and_it_can_be_changed():
    assert Policy(PolicyConfig()).decide(call("anything")).action == "allow"
    assert Policy(PolicyConfig()).decide(call("anything")).rule is None
    strict = Policy(PolicyConfig(default="deny", rules=(PolicyRule(tool="read", action="allow"),)))
    assert strict.decide(call("read", path="a")).action == "allow"
    assert strict.decide(call("shell", cmd="ls")).action == "deny"


def test_an_allowed_call_runs_and_the_decision_is_in_the_event_stream_before_the_tool_result():
    config = PolicyConfig(rules=(PolicyRule(tool="read", action="allow"),))
    agent, model, runs = make_agent(config, [tool_call_response(("read", {"path": "a.txt"})), text_response("done")])
    result = agent.run_sync("go")
    assert runs == [("read", "a.txt")]
    kinds = [e.type for e in result.events]
    assert kinds.index("policy_decided") < kinds.index("tool_returned")


def test_ask_with_no_approver_is_denied_never_run():
    config = PolicyConfig(rules=(PolicyRule(tool="shell", action="ask"),))
    agent, model, runs = make_agent(config, [tool_call_response(("shell", {"cmd": "ls"})), text_response("ok")])
    agent.run_sync("go")
    assert runs == []
    assert "needs approval and no approver is set" in model.requests[1].messages[2].content[0].content


def test_ask_calls_the_given_function_with_the_rule_reason_and_follows_its_answer():
    seen = []

    async def yes(call, reason):
        seen.append((call.name, call.arguments, reason))
        return True, ""

    async def no(call, reason):
        return False, "too risky"

    config = PolicyConfig(rules=(PolicyRule(tool="shell", action="ask", reason="changes the machine"),))
    agent, model, runs = make_agent(config, [tool_call_response(("shell", {"cmd": "ls"})), text_response("ok")], yes)
    agent.run_sync("go")
    assert runs == [("shell", "ls")]
    assert seen == [("shell", {"cmd": "ls"}, "changes the machine")]

    agent, model, runs = make_agent(config, [tool_call_response(("shell", {"cmd": "ls"})), text_response("ok")], no)
    agent.run_sync("go")
    assert runs == []
    assert "shell was not approved: too risky" in model.requests[1].messages[2].content[0].content


def test_the_policy_also_guards_calls_made_at_the_same_time():
    config = PolicyConfig(rules=(PolicyRule(tool="shell", action="deny"),))
    agent, model, runs = make_agent(
        config, [tool_call_response(("shell", {"cmd": "a"}), ("read", {"path": "b"})), text_response("ok")])
    agent.run_sync("go")
    assert runs == [("read", "b")]
    parts = model.requests[1].messages[2].content
    assert [p.is_error for p in parts] == [True, False], "results keep the order of the calls"


def test_policy_is_the_same_on_every_run():
    config = PolicyConfig(rules=(PolicyRule(tool="a*", action="deny"),))
    policy = Policy(config)
    assert {policy.decide(call("alpha")).action for _ in range(5)} == {"deny"}
    assert asyncio.run(asyncio.sleep(0)) is None
