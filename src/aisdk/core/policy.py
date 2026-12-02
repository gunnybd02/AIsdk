"""The tool policy: rules that say, for each tool call, allow, deny, or ask a person.

A rule names a tool (a pattern with ``*`` and ``?``) and may add conditions on the arguments. The first rule that matches
decides; when none matches, ``default`` decides. The check is plain code: it never calls a model, so the same call gets
the same answer every time.

``policy_middleware`` puts the policy in the tool pipeline. A denied call does not run, and the model reads why. For
``ask`` the middleware calls the ``ask`` function it was given (see ``core.approval``); with none, the call is denied,
because a rule that wants a person must never turn into "run it".
"""
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Awaitable, Callable, Optional

from aisdk.contract.config import PolicyConfig, PolicyRule
from aisdk.contract.events import PolicyDecided
from aisdk.contract.messages import ToolCallPart, ToolResultPart
from aisdk.core.pipeline import Handler, Middleware, emit


@dataclass(frozen=True)
class Decision:
    """The ruling on one call: what to do, which rule said so (None for the default), and why."""

    action: str
    rule: Optional[str]
    reason: str


# ``ask`` gets the call and the reason it is asked, and answers (approved, reason).
Ask = Callable[[ToolCallPart, str], Awaitable[tuple[bool, str]]]


def _matches(rule: PolicyRule, call: ToolCallPart) -> bool:
    if not fnmatchcase(call.name, rule.tool):
        return False
    for argument, pattern in rule.when.items():
        if argument not in call.arguments or not fnmatchcase(str(call.arguments[argument]), pattern):
            return False
    return True


class Policy:
    """The rules of a ``PolicyConfig``, ready to rule on calls."""

    def __init__(self, config: PolicyConfig) -> None:
        self._config = config

    def decide(self, call: ToolCallPart) -> Decision:
        """Rule on a call: the first matching rule, else the default."""
        for index, rule in enumerate(self._config.rules, start=1):
            if _matches(rule, call):
                return Decision(rule.action, rule.name or f"rule {index}", rule.reason)
        return Decision(self._config.default, None, "")


def policy_middleware(config: PolicyConfig, ask: Optional[Ask] = None) -> Middleware:
    """A tool middleware that applies the policy. Put it outside the middleware that changes results."""
    policy = Policy(config)

    async def middleware(call: ToolCallPart, nxt: Handler) -> ToolResultPart:
        decision = policy.decide(call)
        emit(PolicyDecided(call_id=call.id, name=call.name, action=decision.action,  # type: ignore[arg-type]
                           rule=decision.rule, reason=decision.reason))
        if decision.action == "allow":
            return await nxt(call)
        who = f"policy ({decision.rule})" if decision.rule else "the default policy"
        if decision.action == "ask":
            if ask is None:
                return _refused(call, f"{call.name} needs approval and no approver is set ({who})")
            approved, why = await ask(call, decision.reason)
            if approved:
                return await nxt(call)
            return _refused(call, f"{call.name} was not approved" + (f": {why}" if why else ""))
        detail = f": {decision.reason}" if decision.reason else ""
        return _refused(call, f"{call.name} is denied by {who}{detail}")

    return middleware


def _refused(call: ToolCallPart, message: str) -> ToolResultPart:
    return ToolResultPart(call_id=call.id, content=message, is_error=True)
