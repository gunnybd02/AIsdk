"""The slice 3 example runs as written, and the docs it ships with point at real files and say what the code does."""
import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADR = ROOT / "docs" / "adr" / "0003-phien-nen-bo-nho.md"


def test_the_session_example_runs_offline_and_the_second_run_sees_the_first(capsys):
    namespace = runpy.run_path(str(ROOT / "examples" / "session.py"), run_name="not_main")
    result = namespace["main"]()
    out = capsys.readouterr().out
    assert result.session_version == 2 and result.text == "Thursday."
    assert "run 1: Noted" in out and "5 messages" in out
    assert "Notes saved in earlier conversations" in out and "load_skill" in out and "memory_save" in out


def test_relative_links_in_the_readme_and_the_new_adr_point_at_files_that_exist():
    for doc in [ROOT / "README.md", ADR]:
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


def test_the_readme_lists_the_new_adr_example_and_the_cli_commands():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in ("0003-phien-nen-bo-nho.md", "examples/session.py", "--session", "aisdk memory list", "[context]", "[memory]",
                   "[instructions]"):
        assert needle in readme, needle


def test_the_adr_states_its_trade_offs_and_every_config_key_it_names_exists():
    text = ADR.read_text(encoding="utf-8")
    assert "Đánh đổi" in text and "SessionConflict" in text and "INTERRUPTED" in text
    from aisdk.contract.config import AgentConfig
    assert {"session", "context", "memory", "instructions"} <= set(AgentConfig.model_fields)
    for strategy in ("none", "clear_tool_results", "window", "summarize"):
        assert strategy in text
