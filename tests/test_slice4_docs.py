"""The slice 4 example runs as written, and the docs point at real files and name the real configuration keys."""
import re
import runpy
from pathlib import Path

from aisdk.contract.config import DurableConfig

ROOT = Path(__file__).resolve().parents[1]
ADR = ROOT / "docs" / "adr" / "0004-chay-ben.md"


def test_the_durable_example_pauses_then_resumes_and_does_each_thing_once(capsys):
    namespace = runpy.run_path(str(ROOT / "examples" / "durable.py"), run_name="not_main")
    namespace["DONE"].clear()
    result = namespace["main"]()
    out = capsys.readouterr().out
    assert result.stop == "completed" and result.steps == 2
    assert "paused: send_email" in out and "state:  paused" in out and "found:" in out and "resume: completed" in out
    assert namespace["DONE"] == ["read Q3", "email to ana@example.com"], "each tool ran exactly once"


def test_relative_links_in_the_readme_and_the_new_adr_point_at_files_that_exist():
    for doc in [ROOT / "README.md", ADR]:
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


def test_the_readme_shows_the_durable_keys_and_commands_and_the_adr_states_its_limits():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in ("0004-chay-ben.md", "examples/durable.py", "[durable]", "unfinished", "aisdk resume", "aisdk runs",
                   "--durable", "agent.resume"):
        assert needle in readme, needle
    text = ADR.read_text(encoding="utf-8")
    for needle in ("Đánh đổi", "RunConflict", "PauseRequested", "plan_resume", "RunFinished", "unfinished"):
        assert needle in text, needle
    assert set(DurableConfig.model_fields) == {"dir", "unfinished"}
