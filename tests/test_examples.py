"""The examples and docs shipped with the package work as written."""
import re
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


def test_relative_links_in_the_readme_and_the_adr_point_at_files_that_exist():
    for doc in [ROOT / "README.md", ROOT / "docs" / "adr" / "0001-kien-truc.md"]:
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"
