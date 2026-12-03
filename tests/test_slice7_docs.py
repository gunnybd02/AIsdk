"""The slice 7 docs point at real files, agree with the experiment table, describe the settings the code has, and hold no key."""
import re
from pathlib import Path

from aisdk.contract.config import AgentConfig

REPO = Path(__file__).resolve().parents[1]
ADR = REPO / "docs" / "adr" / "0007-max-tokens-deepseek.md"
REPORT = REPO / "docs" / "experiments" / "deepseek-max-tokens.md"
README = REPO / "README.md"


def test_relative_links_point_at_files_that_exist():
    for doc in (README, ADR, REPORT):
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


def test_the_costs_in_the_adr_are_the_costs_of_the_experiment_table():
    adr_costs = [float(c.replace(",", ".")) for c in re.findall(r"\$(0,0\d{5})", ADR.read_text(encoding="utf-8").split("## Thử thật")[0])]
    table_costs = [float(c) for c in re.findall(r"\| \$(0\.0\d{5}) \|", REPORT.read_text(encoding="utf-8"))]
    assert adr_costs == table_costs and len(adr_costs) == 4
    assert "$0,0715" in ADR.read_text(encoding="utf-8") and "$0.0715" in REPORT.read_text(encoding="utf-8")


def test_the_settings_and_names_the_docs_describe_are_the_ones_in_the_code():
    from aisdk.contract.events import AnswerTruncated  # noqa: F401
    from aisdk.core.loop import CONTINUE_PROMPT  # noqa: F401
    fields = AgentConfig.model_fields
    assert fields["on_max_tokens"].default == "stop" and fields["max_continuations"].default == 2
    for doc in (ADR, README):
        text = doc.read_text(encoding="utf-8")
        for needle in ("on_max_tokens", "truncated", "AnswerTruncated", "max_continuations"):
            assert needle in text, (doc.name, needle)
    assert "mã thoát 4" in README.read_text(encoding="utf-8") or "thoát mã 4" in README.read_text(encoding="utf-8")


def test_the_adr_says_where_the_code_came_from_and_states_its_limits():
    text = ADR.read_text(encoding="utf-8")
    for needle in ("lần làm thứ 4", "17/17", "Đánh đổi", "CONTINUE_PROMPT", "30 trên 40", "OPENROUTERKEY1", "rỗng"):
        assert needle in text, needle


def test_no_key_looking_text_in_the_new_docs():
    pattern = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}")
    for doc in (README, ADR, REPORT, REPO / "docs" / "specs" / "max-tokens.md", REPO / "tests" / "experiments" / "implementer.py"):
        assert not pattern.search(doc.read_text(encoding="utf-8")), doc
