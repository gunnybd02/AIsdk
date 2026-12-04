"""The examples shipped with the package run offline as written."""
import runpy
from pathlib import Path

from aisdk.cli.main import SAMPLE_CONFIG
from aisdk.config_loader import load_config

ROOT = Path(__file__).resolve().parents[1]


def test_hello_runs_offline_and_uses_its_tool(capsys):
    namespace = runpy.run_path(str(ROOT / "examples" / "hello.py"), run_name="not_main")
    result = namespace["main"]()
    assert result.stop == "completed" and "5" in result.text
    out = capsys.readouterr().out
    assert "The sum is 5." in out and "stopped: completed" in out


def test_the_sample_written_by_init_is_the_example_file_and_loads():
    assert (ROOT / "examples" / "aisdk.toml").read_text(encoding="utf-8") == SAMPLE_CONFIG
    assert load_config(ROOT / "examples" / "aisdk.toml").model


def test_the_session_example_runs_offline_and_the_second_run_sees_the_first(capsys):
    namespace = runpy.run_path(str(ROOT / "examples" / "session.py"), run_name="not_main")
    result = namespace["main"]()
    out = capsys.readouterr().out
    assert result.session_version == 2 and result.text == "Thursday."
    assert "run 1: Noted" in out and "5 messages" in out
    assert "Notes saved in earlier conversations" in out and "load_skill" in out and "memory_save" in out


def test_the_durable_example_pauses_then_resumes_and_does_each_thing_once(capsys):
    namespace = runpy.run_path(str(ROOT / "examples" / "durable.py"), run_name="not_main")
    namespace["DONE"].clear()
    result = namespace["main"]()
    out = capsys.readouterr().out
    assert result.stop == "completed" and result.steps == 2
    assert "paused: send_email" in out and "state:  paused" in out and "found:" in out and "resume: completed" in out
    assert namespace["DONE"] == ["read Q3", "email to ana@example.com"], "each tool ran exactly once"


def test_the_openrouter_example_pins_the_host_keeps_the_reasoning_and_sends_it_back_unchanged(capsys):
    result = runpy.run_path(str(ROOT / "examples" / "openrouter.py"), run_name="not_main")["main"]()
    out = capsys.readouterr().out
    assert result.text.startswith("Yes, I am sure") and result.session_version == 2
    assert "pinned:   provider={'only': ['sail-research/fp4/us'], 'allow_fallbacks': False}" in out
    assert "served:   Sail Research answered" in out and "reasoning sent back unchanged: True" in out
