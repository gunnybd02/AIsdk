"""Durable runs end to end: durable runs built from a configuration, paused for approval, resumed, and driven from the command line."""
import asyncio
import json
import textwrap
import uuid

import pytest

from aisdk.adapters.filerun import FileRunStore
from aisdk.cli import main as cli
from aisdk.cli.main import main
from aisdk.config_loader import build_agent, config_from_dict
from aisdk.contract import ToolResultPart
from aisdk.contract.errors import ConfigError
from aisdk.core.agent import Agent
from aisdk.testkit import FakeModel, text_response, tool_call_response
from aisdk.testkit.approvers import ScriptedApprover


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def mail(tmp_path, monkeypatch):
    """A tool module that writes a line to a log each time it really sends, so a test can count the sends."""
    name = f"mailtool_{uuid.uuid4().hex[:8]}"
    log = tmp_path / "sent.log"
    (tmp_path / f"{name}.py").write_text(textwrap.dedent(f'''
        def send_mail(to: str) -> str:
            """Send an email."""
            with open({str(log)!r}, "a", encoding="utf-8") as out:
                out.write(to + "\\n")
            return "sent to " + to
    '''), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))

    class Mail:
        tool = f"{name}:send_mail"

        @property
        def sent(self):
            return log.read_text(encoding="utf-8").split() if log.exists() else []

    return Mail()


def config(tmp_path, mail, **extra):
    base = {"model": "fake/x", "tools": [mail.tool], "durable": {"dir": str(tmp_path / "runs")},
            "policy": {"rules": [{"tool": "send_mail", "action": "ask", "reason": "sends mail"}]}}
    return config_from_dict({**base, **extra})


def send_script():
    return [tool_call_response(("send_mail", {"to": "ana"})), text_response("mail sent")]


def test_a_configuration_with_a_durable_directory_makes_a_durable_agent_that_checkpoints_every_run(tmp_path, mail):
    model = FakeModel([text_response("hello")])
    agent = build_agent(config(tmp_path, mail), providers=[model])
    result = run(agent.run("hi"))
    saved = run(FileRunStore(tmp_path / "runs").load(result.run_id))
    assert saved.status == "finished" and saved.stop == "completed" and saved.text == "hello" and saved.task == "hi"


def test_a_call_marked_ask_with_nobody_to_ask_pauses_the_run_and_resume_approves_it_later(tmp_path, mail):
    model = FakeModel(send_script()[:1])
    paused = run(build_agent(config(tmp_path, mail), providers=[model]).run("tell Ana"))
    assert paused.stop == "paused" and mail.sent == [] and paused.pending[0].reason == "sends mail"
    later = build_agent(config(tmp_path, mail), providers=[FakeModel(send_script()[1:])])  # a new agent: a new process
    done = run(later.resume(paused.run_id, decisions={paused.pending[0].call.id: True}))
    assert done.stop == "completed" and done.text == "mail sent" and mail.sent == ["ana"]


def test_an_approver_given_in_code_still_answers_live_and_the_run_does_not_pause(tmp_path, mail):
    model = FakeModel(send_script())
    agent = build_agent(config(tmp_path, mail), providers=[model], approver=ScriptedApprover([True]))
    result = run(agent.run("tell Ana"))
    assert result.stop == "completed" and mail.sent == ["ana"]


def test_the_unfinished_setting_reaches_the_agent_and_a_bad_value_is_a_clear_error(tmp_path, mail):
    agent = build_agent(config(tmp_path, mail, durable={"dir": str(tmp_path / "r"), "unfinished": "rerun"}),
                        providers=[FakeModel([])])
    assert agent._unfinished == "rerun"
    with pytest.raises(ConfigError, match="unfinished"):
        config_from_dict({"model": "a/b", "durable": {"unfinished": "never"}})


def test_durable_runs_work_together_with_a_session_and_memory(tmp_path, mail):
    extra = {"session": {"dir": str(tmp_path / "s")}, "memory": {"dir": str(tmp_path / "m"), "recall": 2}}
    first = build_agent(config(tmp_path, mail, **extra), providers=[FakeModel(send_script()[:1])])
    paused = run(first.run("tell Ana the news", session="chat"))
    assert paused.stop == "paused"
    second = build_agent(config(tmp_path, mail, **extra), providers=[FakeModel(send_script()[1:])])
    done = run(second.resume(paused.run_id, decisions={"call_1": True}))
    assert done.session_id == "chat" and done.session_version == 1 and mail.sent == ["ana"]


def test_without_a_durable_setting_the_agent_has_no_run_store_and_an_ask_with_no_approver_is_denied_as_before(tmp_path, mail):
    plain = config_from_dict({"model": "fake/x", "tools": [mail.tool],
                              "policy": {"rules": [{"tool": "send_mail", "action": "ask"}]}})
    model = FakeModel([tool_call_response(("send_mail", {"to": "ana"})), text_response("ok")])
    result = run(build_agent(plain, providers=[model]).run("go"))
    assert result.stop == "completed" and mail.sent == []
    part = model.requests[1].messages[-1].content[0]
    assert isinstance(part, ToolResultPart) and "needs approval and no approver is set" in part.content


# --- the command line -------------------------------------------------------------------------------------------------
@pytest.fixture
def cli_models(monkeypatch):
    """Make the command line use scripted models: each call of build_agent gets the next list of answers."""
    scripts = []
    real = cli.build_agent

    def build(config, **kw):
        return real(config, providers=[FakeModel(scripts.pop(0))], **kw)

    monkeypatch.setattr(cli, "build_agent", build)
    return scripts


def cli_config(tmp_path, mail):
    path = tmp_path / "aisdk.toml"
    path.write_text(textwrap.dedent(f"""
        model = "fake/x"
        tools = ["{mail.tool}"]
        [durable]
        dir = "{tmp_path / 'runs'}"
        [[policy.rules]]
        tool = "send_mail"
        action = "ask"
        reason = "sends mail"
    """), encoding="utf-8")
    return str(path)


def run_id_from(capsys):
    out = capsys.readouterr()
    return next(line.split()[5] for line in out.err.splitlines() if line.startswith("carry on with: aisdk resume"))


def test_cli_a_run_that_needs_approval_pauses_with_exit_code_3_and_says_how_to_carry_on(tmp_path, mail, cli_models, capsys):
    cli_models.append(send_script()[:1])
    assert main(["run", "tell Ana", "--config", cli_config(tmp_path, mail)]) == 3
    err = capsys.readouterr().err
    assert "[paused]" in err and "waiting for approval: send_mail" in err and "[call_1]" in err and "sends mail" in err
    assert "aisdk resume" in err and "--approve call_1" in err and mail.sent == []


def test_cli_runs_lists_the_paused_run_and_resume_with_approve_finishes_it_once(tmp_path, mail, cli_models, capsys):
    config_path = cli_config(tmp_path, mail)
    cli_models.append(send_script()[:1])
    assert main(["run", "tell Ana", "--config", config_path]) == 3
    run_id = run_id_from(capsys)
    assert main(["runs", "--config", config_path]) == 0
    listing = capsys.readouterr().out
    assert run_id in listing and "paused" in listing and "waiting for call_1" in listing
    assert main(["runs", "--config", config_path, "--status", "finished"]) == 0
    assert capsys.readouterr().out == ""
    cli_models.append(send_script()[1:])
    assert main(["resume", run_id, "--approve", "call_1", "--config", config_path]) == 0
    assert "mail sent" in capsys.readouterr().out and mail.sent == ["ana"]
    cli_models.append([])
    assert main(["resume", run_id, "--config", config_path]) == 1
    assert "already finished" in capsys.readouterr().err
    assert main(["runs", "--config", config_path, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data[0]["status"] == "finished" and "messages" not in data[0]


def test_cli_resume_with_deny_tells_the_model_and_never_sends(tmp_path, mail, cli_models, capsys):
    config_path = cli_config(tmp_path, mail)
    cli_models.append(send_script()[:1])
    main(["run", "tell Ana", "--config", config_path])
    run_id = run_id_from(capsys)
    cli_models.append([text_response("understood, not sent")])
    assert main(["resume", run_id, "--deny", "call_1", "--config", config_path]) == 0
    assert "not sent" in capsys.readouterr().out and mail.sent == []


def test_cli_resume_says_so_when_the_arguments_or_the_configuration_are_wrong(tmp_path, mail, cli_models, capsys):
    config_path = cli_config(tmp_path, mail)
    cli_models.append([])
    assert main(["resume", "x", "--approve", "c1", "--deny", "c1", "--config", config_path]) == 1
    assert "both approved and refused" in capsys.readouterr().err
    assert main(["resume", "nope", "--config", config_path]) == 1
    assert "no saved run" in capsys.readouterr().err
    plain = tmp_path / "plain.toml"
    plain.write_text('model = "echo/demo"\n', encoding="utf-8")
    assert main(["resume", "x", "--config", str(plain)]) == 1
    assert "no [durable] dir" in capsys.readouterr().err
    assert main(["runs", "--config", str(plain)]) == 1
    assert "no [durable] dir" in capsys.readouterr().err


def test_cli_run_durable_makes_a_run_that_can_be_listed_and_a_plain_run_leaves_no_files(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["run", "hello", "--model", "echo/demo"]) == 0
    assert not (tmp_path / ".aisdk").exists()
    assert main(["run", "hello", "--model", "echo/demo", "--durable"]) == 0
    saved = run(FileRunStore(tmp_path / ".aisdk" / "runs").list())
    assert len(saved) == 1


def test_the_package_exports_the_durable_names():
    import aisdk
    for name in ("DurableConfig", "RunCheckpoint", "RunStore", "RunConflict", "InMemoryRunStore", "FileRunStore"):
        assert getattr(aisdk, name)
