"""The command line: init, run, exit codes, and `python -m aisdk`."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from aisdk.cli import main as cli
from aisdk.cli.main import SAMPLE_CONFIG, main

SRC = Path(__file__).resolve().parents[1] / "src"


def test_init_writes_the_sample_and_refuses_to_overwrite_it(tmp_path, capsys):
    target = tmp_path / "aisdk.toml"
    assert main(["init", str(target)]) == 0
    assert target.read_text(encoding="utf-8") == SAMPLE_CONFIG
    target.write_text("mine", encoding="utf-8")
    assert main(["init", str(target)]) == 1
    assert target.read_text(encoding="utf-8") == "mine" and "already exists" in capsys.readouterr().err
    assert main(["init", str(target), "--force"]) == 0
    assert target.read_text(encoding="utf-8") == SAMPLE_CONFIG


def test_run_with_the_echo_model_prints_the_answer_and_a_usage_line(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["run", "hello there", "--model", "echo/demo"]) == 0
    out = capsys.readouterr()
    assert "echo: hello there" in out.out and "tokens" in out.err


def test_run_reads_the_configuration_file_and_the_flag_overrides_its_model(tmp_path, capsys):
    config = tmp_path / "c.toml"
    config.write_text('model = "echo/a"\nfallback = ["echo/b"]\n', encoding="utf-8")
    assert main(["run", "hi", "--config", str(config)]) == 0
    assert "echo: hi" in capsys.readouterr().out
    assert main(["run", "hi again", "--config", str(config), "--model", "echo/z"]) == 0


def test_run_without_any_configuration_says_so_and_fails(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["run", "hi"]) == 1
    assert "no configuration found" in capsys.readouterr().err


def test_run_json_prints_one_parseable_result(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["run", "hi", "--model", "echo/demo", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["stop"] == "completed" and data["events"]


def test_run_stream_prints_text_as_it_arrives(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["run", "hi", "--model", "echo/demo", "--stream"]) == 0
    assert "echo: hi" in capsys.readouterr().out


def test_exit_codes_tell_a_budget_stop_from_a_failure(monkeypatch):
    from aisdk.contract import Usage

    for stop, code in [("completed", 0), ("budget", 2), ("cancelled", 1), ("error", 1)]:
        class Result:
            text = "x"
            usage = Usage()
            events = []
            steps = 1
            error = None

            def __init__(self, stop=stop):
                self.stop = stop

        class Agent:
            async def run(self, task, _r=Result):
                return _r()

        monkeypatch.setattr(cli, "build_agent", lambda *a, **k: Agent())
        assert main(["run", "hi", "--model", "echo/x"]) == code, stop


def test_no_command_prints_help_and_returns_2(capsys):
    assert main([]) == 2
    assert "usage" in capsys.readouterr().out.lower()


def test_python_dash_m_aisdk_runs_in_a_new_process(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-m", "aisdk", "run", "ping", "--model", "echo/demo"],
                          capture_output=True, text=True, env=env, cwd=tmp_path, timeout=60)
    assert done.returncode == 0 and "echo: ping" in done.stdout
