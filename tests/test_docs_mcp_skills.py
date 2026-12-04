"""ADR 0006 (real MCP servers, real skills, the cost of a code-reading task) gives its numbers, findings and limits."""
import re
from pathlib import Path

ADR = Path(__file__).resolve().parents[1] / "docs" / "adr" / "0006-mcp-that-skills-that-chi-phi.md"


def test_the_adr_gives_its_numbers_findings_and_limits():
    text = ADR.read_text(encoding="utf-8")
    for needle in ("Kết quả thật", "Đánh đổi", "$0,0144", "0,001480", "0,002291", "45/45", "33/33", "max_tokens", "node_modules",
                   "get_closest_marker", "stop=\"completed\"", "search_files", "28 test đỏ"):
        assert needle in text, needle
    rows = [line for line in text.splitlines() if re.match(r"^\| (Không skill|Có skill|\|)", line) or re.match(r"^\| \| \d \|", line)]
    assert len(rows) >= 9, "the table has the nine runs"


def test_the_nine_costs_in_the_adr_add_up_to_the_total_it_states():
    costs = [float(c.replace(",", ".")) for c in re.findall(r"\$(0,00\d{4})", ADR.read_text(encoding="utf-8").split("Trung bình")[0])]
    assert len(costs) == 9
    assert abs(sum(costs) - 0.014435) < 1e-9 and "$0,0144" in ADR.read_text(encoding="utf-8")
