"""The slice 5 example runs offline as written, and the docs point at real files and name the real keys."""
import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADR = ROOT / "docs" / "adr" / "0005-openrouter-chay-that.md"


def test_the_openrouter_example_pins_the_host_keeps_the_reasoning_and_sends_it_back_unchanged(capsys):
    result = runpy.run_path(str(ROOT / "examples" / "openrouter.py"), run_name="not_main")["main"]()
    out = capsys.readouterr().out
    assert result.text.startswith("Yes, I am sure") and result.session_version == 2
    assert "pinned:   provider={'only': ['sail-research/fp4/us'], 'allow_fallbacks': False}" in out
    assert "served:   Sail Research answered" in out and "reasoning sent back unchanged: True" in out


def test_relative_links_in_the_readme_and_the_new_adr_point_at_files_that_exist():
    for doc in [ROOT / "README.md", ADR]:
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


def test_the_readme_shows_the_openrouter_keys_the_live_command_and_the_adr_states_its_results_and_limits():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in ("0005-openrouter-chay-that.md", "examples/openrouter.py", "[provider_options.openrouter]", "allow_fallbacks",
                   "AISDK_LIVE=1", "OPENROUTER_API_KEY", "reasoning"):
        assert needle in readme, needle
    text = ADR.read_text(encoding="utf-8")
    for needle in ("Đánh đổi", "served_by", "reasoning_details", "InferenceNet", "5120", "5248", "allow_fallbacks", "api_key"):
        assert needle in text, needle
    assert "KEY" not in text.replace("OPENROUTER_API_KEY", "").replace("OPENROUTERKEY1", "").replace("api_key", ""), "no key in the docs"


def test_the_docs_hold_no_secret_looking_text():
    for doc in (ROOT / "README.md", ADR, ROOT / "examples" / "openrouter.py", ROOT / "tests" / "live" / "conftest.py"):
        assert not re.search(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}", doc.read_text(encoding="utf-8")), doc
