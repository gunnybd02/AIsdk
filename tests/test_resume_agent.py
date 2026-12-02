"""Agent.resume: kill a run at every point where it saves, resume it, and check nothing done is done twice."""
import asyncio
from collections import Counter

import pytest

from aisdk.contract import Message, ToolResultPart
from aisdk.contract.config import PolicyConfig, PolicyRule
from aisdk.contract.errors import ConfigError
from aisdk.core.agent import Agent, ResumeApprover
from aisdk.core.approval import make_ask
from aisdk.core.pause import DeferringApprover
from aisdk.core.policy import policy_middleware
from aisdk.core.resume import UNFINISHED
from aisdk.core.runstore import InMemoryRunStore
from aisdk.core.session import InMemorySessionStore
from aisdk.core.tools import function_tool
from aisdk.ports.runstore import RunConflict
from aisdk.testkit import FakeClock, FakeModel, text_response, tool_call_response


def run(coro):
    return asyncio.run(coro)


class Died(BaseException):
    """The process was killed. A BaseException, so nothing in the SDK may swallow it."""


class MortalStore(InMemoryRunStore):
    """A store that dies at its Nth save, and then keeps refusing every save, like a dead process. ``revive`` lets it work again."""

    def __init__(self, die_at=None):
        super().__init__(FakeClock())
        self.saves = 0
        self.die_at = die_at
        self.dead = False

    async def save(self, checkpoint, expected_version):
        if self.dead:
            raise Died()
        self.saves += 1
        if self.die_at is not None and self.saves == self.die_at:
            self.dead = True
            raise Died()
        return await super().save(checkpoint, expected_version)

    def revive(self):
        self.dead = False
        self.die_at = None


class World:
    """What the tools did in the outside world: every execution is counted, whichever process it was in."""

    def __init__(self):
        self.effects = Counter()

        @function_tool
        def charge(account: str) -> str:
            """Charge an account."""
            self.effects[("charge", account)] += 1
            return f"charged {account}"

        @function_tool
        def email(to: str) -> str:
            """Send an email."""
            self.effects[("email", to)] += 1
            return f"emailed {to}"

        @function_tool
        def read(path: str) -> str:
            """Read."""
            self.effects[("read", path)] += 1
            return "data"

        self.tools = [charge, email, read]


def script(have_steps):
    """The answers a model gives from the point a run is at: the first answer asks for tools, the second is final."""
    answers = [tool_call_response(("charge", {"account": "a1"}), ("email", {"to": "ana"})), text_response("all done")]
    return answers[have_steps:]


def agent(store, world, model, **kw):
    return Agent(model="fake/x", providers=[model], tools=world.tools, run_store=store, clock=FakeClock(), **kw)


def full_run_saves():
    store = MortalStore()
    run(agent(store, World(), FakeModel(script(0))).run("pay and tell Ana"))
    return store.saves


def test_a_whole_run_makes_a_known_number_of_saves_so_the_kill_points_below_cover_all_of_them():
    assert full_run_saves() >= 8


@pytest.mark.parametrize("policy", ["fail", "rerun"])
@pytest.mark.parametrize("die_at", range(1, 13))
def test_kill_the_process_at_each_save_then_resume_and_the_run_ends_right_without_repeating_done_work(die_at, policy):
    world = World()
    store = MortalStore(die_at=die_at)
    try:
        finished = run(agent(store, world, FakeModel(script(0)), unfinished=policy).run("pay and tell Ana"))
    except Died:
        finished = None
    if finished is not None:  # the run was shorter than die_at: nothing was killed
        assert die_at > full_run_saves() and finished.text == "all done"
        return
    store.revive()
    ids = run(store.list())
    if not ids:  # killed at the very first save: nothing was kept, so there is nothing to resume
        assert die_at == 1 and not world.effects
        return
    saved = run(store.load(ids[0]))
    assert saved.status == "running"
    resumed = run(agent(store, world, FakeModel(script(saved.steps)), unfinished=policy).resume(ids[0]))
    assert resumed.stop == "completed" and resumed.text == "all done" and resumed.run_id == ids[0]
    assert resumed.steps == 2 and resumed.usage.input_tokens == 20, "steps and usage add up across the process"
    limit = 1 if policy == "fail" else 2
    assert all(count <= limit for count in world.effects.values()), world.effects
    for call_id, tool in (("call_1", "charge"), ("call_2", "email")):
        if call_id in saved.done_results:
            assert sum(c for (name, _), c in world.effects.items() if name == tool) == 1, "a done call is never run again"
    final = run(store.load(ids[0]))
    assert final.status == "finished" and final.stop == "completed" and final.messages == resumed.messages


def die_with_a_call_begun():
    """Kill a run at the first save that leaves a call begun and unanswered. Returns (world, store, run id)."""
    for die_at in range(1, 13):
        world, store = World(), MortalStore(die_at=die_at)
        try:
            run(agent(store, world, FakeModel(script(0))).run("pay"))
        except Died:
            store.revive()
            ids = run(store.list())
            if ids and run(store.load(ids[0])).started:
                return world, store, ids[0]
    raise AssertionError("no kill point left a call begun")


def test_a_call_that_had_begun_when_the_process_died_is_closed_with_an_error_the_model_can_read_by_default():
    world, store, run_id = die_with_a_call_begun()
    begun = set(run(store.load(run_id)).started)
    model = FakeModel(script(1))
    resumed = run(agent(store, world, model).resume(run_id))
    results = {p.call_id: p for p in model.requests[0].messages[-1].content if isinstance(p, ToolResultPart)}
    assert set(results) == {"call_1", "call_2"}
    assert all(results[c].content == UNFINISHED and results[c].is_error for c in begun)
    assert resumed.events[0].type == "run_resumed" and resumed.events[0].failed == len(begun) and resumed.events[0].rerun == 0
    assert all(count <= 1 for count in world.effects.values()), "the begun call was not repeated"


def test_with_rerun_the_unfinished_call_runs_again():
    world, store, run_id = die_with_a_call_begun()
    begun = set(run(store.load(run_id)).started)
    resumed = run(agent(store, world, FakeModel(script(1)), unfinished="rerun").resume(run_id))
    assert resumed.events[0].rerun == len(begun) and resumed.events[0].failed == 0 and resumed.text == "all done"


# --- pausing for a person ---------------------------------------------------------------------------------------------
def approval_agent(store, world, model, **kw):
    rules = (PolicyRule(tool="email", action="ask", reason="writes to a person"),)
    middleware = [policy_middleware(PolicyConfig(rules=rules), make_ask(ResumeApprover()))]
    return Agent(model="fake/x", providers=[model], tools=world.tools, run_store=store, clock=FakeClock(),
                 tool_middleware=middleware, **kw)


def paused_run():
    world, store = World(), InMemoryRunStore(FakeClock())
    result = run(approval_agent(store, world, FakeModel(script(0))).run("pay and tell Ana"))
    assert result.stop == "paused"
    return world, store, result


def test_a_run_paused_for_approval_is_listed_and_waits_with_the_tool_that_needs_a_person():
    world, store, result = paused_run()
    assert world.effects == Counter({("charge", "a1"): 1}) and result.pending[0].call.name == "email"
    listed = run(approval_agent(store, world, FakeModel([])).runs("paused"))
    assert [c.run_id for c in listed] == [result.run_id] and run(approval_agent(store, world, FakeModel([])).runs("finished")) == []


def test_resume_with_an_approval_runs_the_tool_once_and_finishes():
    world, store, paused = paused_run()
    model = FakeModel(script(1))
    done = run(approval_agent(store, world, model).resume(paused.run_id, decisions={"call_2": True}))
    assert done.stop == "completed" and done.text == "all done"
    assert world.effects == Counter({("charge", "a1"): 1, ("email", "ana"): 1})
    assert done.steps == 2 and run(store.load(paused.run_id)).status == "finished"


def test_resume_with_a_refusal_lets_the_model_read_why_and_the_tool_never_runs():
    world, store, paused = paused_run()
    model = FakeModel(script(1))
    done = run(approval_agent(store, world, model).resume(paused.run_id, decisions={"call_2": False}))
    sent = {p.call_id: p for p in model.requests[0].messages[-1].content}
    assert sent["call_2"].is_error and "was not approved" in sent["call_2"].content
    assert done.stop == "completed" and ("email", "ana") not in world.effects


def test_resume_with_no_decision_pauses_again_and_a_later_resume_can_still_approve():
    world, store, paused = paused_run()
    again = run(approval_agent(store, world, FakeModel([])).resume(paused.run_id))
    assert again.stop == "paused" and [p.call.id for p in again.pending] == ["call_2"] and world.effects[("email", "ana")] == 0
    done = run(approval_agent(store, world, FakeModel(script(1))).resume(paused.run_id, decisions={"call_2": True}))
    assert done.stop == "completed" and world.effects[("email", "ana")] == 1 and world.effects[("charge", "a1")] == 1


# --- guards -----------------------------------------------------------------------------------------------------------
def test_resume_of_a_finished_run_a_missing_run_or_a_wrong_decision_is_a_clear_error():
    world, store = World(), InMemoryRunStore(FakeClock())
    done = run(agent(store, world, FakeModel(script(0))).run("go"))
    other = agent(store, world, FakeModel([]))
    with pytest.raises(ConfigError, match="already finished"):
        run(other.resume(done.run_id))
    with pytest.raises(ConfigError, match="no saved run"):
        run(other.resume("nope"))
    with pytest.raises(ConfigError, match="not allowed"):
        run(other.resume("../x"))
    _, pstore, paused = paused_run()
    with pytest.raises(ConfigError, match="not waiting for call_9"):
        run(approval_agent(pstore, World(), FakeModel([])).resume(paused.run_id, decisions={"call_9": True}))


def test_without_a_run_store_resume_and_runs_say_so_and_run_behaves_as_before():
    plain = Agent(model="fake/x", providers=[FakeModel([text_response("hi")])])
    with pytest.raises(ConfigError, match="no run store"):
        run(plain.resume("x"))
    with pytest.raises(ConfigError, match="no run store"):
        run(plain.runs())
    assert run(plain.run("hello")).text == "hi"


def test_two_processes_resuming_the_same_run_cannot_both_go_on():
    world = World()
    store = MortalStore(die_at=4)
    with pytest.raises(Died):
        run(agent(store, world, FakeModel(script(0))).run("pay"))
    store.revive()
    run_id = run(store.list())[0]
    first = agent(store, world, FakeModel(script(1)))
    checkpoint = run(store.load(run_id))
    run(first.resume(run_id))  # the first process resumes and finishes
    # a second process that read the same checkpoint before that tries to go on: its save is based on a stale version
    from aisdk.core.runner import Durable, RunSetup
    stale = Agent(model="fake/x", providers=[FakeModel(script(1))], tools=World().tools, run_store=store, clock=FakeClock())
    with pytest.raises(RunConflict):
        run(stale._runner.run(checkpoint.messages, None, RunSetup(durable=Durable(store, "fail", checkpoint))))


def test_a_durable_run_with_a_session_saves_the_session_only_when_it_finishes():
    world, runs = World(), InMemoryRunStore(FakeClock())
    sessions = InMemorySessionStore()
    paused_agent = approval_agent(runs, world, FakeModel(script(0)), session_store=sessions)
    paused = run(paused_agent.run("pay and tell Ana", session="chat"))
    assert paused.stop == "paused" and run(sessions.load("chat")) is None
    done = run(approval_agent(runs, world, FakeModel(script(1)), session_store=sessions).resume(
        paused.run_id, decisions={"call_2": True}))
    assert done.session_id == "chat" and done.session_version == 1
    assert run(sessions.load("chat")).messages[-1].text == "all done"
