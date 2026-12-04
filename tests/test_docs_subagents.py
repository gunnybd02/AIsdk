"""ADR 0011 (several agents) is true: its cost table adds up to the totals and ratios it states, and it gives the live numbers,
the design and the recommendations."""
import re
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
ADR = REPO / "docs" / "adr" / "0011-nhieu-agent.md"
TEXT = ADR.read_text(encoding="utf-8")


def money(cell):
    return float(re.search(r"\$(0,\d+)", cell).group(1).replace(",", "."))


def test_the_adr_cost_table_adds_up_to_its_totals_and_ratios():
    rows = [line for line in TEXT.splitlines() if re.match(r"^\| (Claude Haiku|DeepSeek) \|", line)]
    assert len(rows) == 4
    totals = []
    for row in rows:
        cells = [c.strip() for c in row.strip("|").split("|")]
        calls = [money(c) for c in cells[2:6]]
        assert abs(sum(calls) - money(cells[6])) < 6e-7, row
        totals.append(sum(calls))
    claude_cached, claude_plain, deepseek_named, deepseek_new = totals
    assert f"**{str(round(claude_plain / claude_cached, 1)).replace('.', ',')} lần**" in TEXT
    assert f"**{str(round(deepseek_new / deepseek_named, 1)).replace('.', ',')} lần**" in TEXT
    first_cached, first_plain = money(rows[0].split("|")[3]), money(rows[1].split("|")[3])
    assert f"**{round((first_cached / first_plain - 1) * 100)}%**" in TEXT


def test_the_adr_gives_the_live_numbers_the_design_and_the_recommendations():
    for needle in ("$0,000356", "$0,000769", "7 units of coffee", "$0,001456", "$0,000232", "$0,001688", "75%", "90%",
                   "x-anthropic-billing-header", "`delegate`", "`Purse`", "`subagent:<name>`", "`cache = \"none\"`", "`tool_map`",
                   "`model_map`", "`inherit`", "--by agent", "Khuyến nghị để không nổ bill", "Đánh đổi", "handoff"):
        assert needle in TEXT, needle
    assert len(re.findall(r"^\d\. ", TEXT.split("## Khuyến nghị")[1].split("##")[0], re.M)) == 6
