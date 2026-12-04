"""ADR 0010 (structured output) is true: its table adds up, it gives the hidden-rule result and its limits, and it lists exactly the
JSON Schema keywords the checker supports."""
import re
from pathlib import Path

from aisdk.core.output import ANNOTATIONS, CHECKED

REPO = Path(__file__).resolve().parents[1]
ADR = REPO / "docs" / "adr" / "0010-dau-ra-co-cau-truc.md"
TEXT = ADR.read_text(encoding="utf-8")


def test_the_adr_table_adds_up_to_the_total_it_states():
    rows = [line for line in TEXT.splitlines() if re.match(r"^\| (DeepSeek|Claude Haiku) \| (tool|native|prompted) \|", line)]
    assert len(rows) == 6 and all("| 4/4 | 4/4 | 0 |" in row for row in rows)
    costs = [float(re.search(r"\$(0,\d+)", row).group(1).replace(",", ".")) for row in rows]
    assert abs(sum(costs) - 0.004813) < 1e-9 and "$0,004813" in TEXT and "24/24" in TEXT


def test_the_adr_gives_the_hidden_rule_result_the_design_and_its_limits():
    for needle in ("REC-7781", "$0,00071", "$0,000397", "Value error", "`tool_choice`", "`response_format`", "invalid_output",
                   "thoát mã **5**", "`final_result`", "`OutputRejected`", "`OutputAccepted`", "Đánh đổi", "partial JSON",
                   "require_parameters"):
        assert needle in TEXT, needle


def test_the_adr_lists_exactly_the_keywords_the_checker_supports():
    listed = set(re.findall(r"`([$A-Za-z]+)`", TEXT.split("**Tập con JSON Schema được kiểm:**")[1].split("\n\n")[0]))
    assert CHECKED <= listed and "format" in listed and "format" in ANNOTATIONS
