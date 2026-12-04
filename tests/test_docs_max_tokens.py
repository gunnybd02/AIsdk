"""ADR 0007 (answers cut at max_tokens, and DeepSeek fixing it) agrees with the experiment table and describes the settings the
code has."""
import re
from pathlib import Path

from aisdk.contract.config import AgentConfig

REPO = Path(__file__).resolve().parents[1]
ADR = REPO / "docs" / "adr" / "0007-max-tokens-deepseek.md"
REPORT = REPO / "docs" / "experiments" / "deepseek-max-tokens.md"


def test_the_costs_in_the_adr_are_the_costs_of_the_experiment_table():
    adr_costs = [float(c.replace(",", ".")) for c in re.findall(r"\$(0,0\d{5})", ADR.read_text(encoding="utf-8").split("## Thử thật")[0])]
    table_costs = [float(c) for c in re.findall(r"\| \$(0\.0\d{5}) \|", REPORT.read_text(encoding="utf-8"))]
    assert adr_costs == table_costs and len(adr_costs) == 4
    assert "$0,0715" in ADR.read_text(encoding="utf-8") and "$0.0715" in REPORT.read_text(encoding="utf-8")


def test_the_settings_and_names_the_adr_describes_are_the_ones_in_the_code():
    from aisdk.contract.events import AnswerTruncated  # noqa: F401
    from aisdk.core.loop import CONTINUE_PROMPT  # noqa: F401
    fields = AgentConfig.model_fields
    assert fields["on_max_tokens"].default == "stop" and fields["max_continuations"].default == 2
    text = ADR.read_text(encoding="utf-8")
    for needle in ("on_max_tokens", "truncated", "AnswerTruncated", "max_continuations"):
        assert needle in text, needle


def test_the_adr_says_where_the_code_came_from_and_states_its_limits():
    text = ADR.read_text(encoding="utf-8")
    for needle in ("lần làm thứ 4", "17/17", "Đánh đổi", "CONTINUE_PROMPT", "30 trên 40", "OPENROUTERKEY1", "rỗng"):
        assert needle in text, needle
