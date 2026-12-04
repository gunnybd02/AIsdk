"""The report on Codex's unpriced calls says what its data says: the table, the totals and the load batch's numbers are computed
from results.json, and the docs index and the changelog point at it."""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "experiments" / "codex-loi-goi-do-dang.md"
TEXT = DOC.read_text(encoding="utf-8")
DATA = json.loads((REPO / "docs" / "experiments" / "codex-unfinished" / "results.json").read_text(encoding="utf-8"))
NAMES = {"codex": "Codex", "claude-code": "Claude Code"}


def vn(x, digits):
    return f"{x:.{digits}f}".replace(".", ",")


def money(x):
    sign = "−" if x < 0 else "+"
    return f"{sign}${vn(abs(x), 5)}"


def table(header):
    lines = TEXT.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(header))
    rows = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        rows.append([c.strip() for c in line.strip("|").split("|")])
    return rows


def test_the_table_is_every_run_one_at_a_time():
    rows = table("| Harness | Commit")
    assert len(rows) == len(DATA["runs"])
    for row, r in zip(rows, DATA["runs"]):
        assert row == [NAMES[r["harness"]], f"`{r['commit']}`", str(r["calls"]), f"{vn(r['seconds'], 0)} s",
                       f"${vn(r['ledger_cost_usd'], 5)}", f"${vn(r['key_charged_usd'], 5)}", money(r["gap_usd"])], row


def test_the_totals_and_the_load_batch_come_from_the_results():
    runs = DATA["runs"]
    answered = sum(r["calls"] for r in runs)
    gap = round((1 - DATA["key_charged_usd"] / DATA["ledger_cost_usd"]) * 100)
    spread = max(abs(r["gap_usd"]) for r in runs)
    together = DATA["together"]
    calls = [c for r in together["runs"] for c in r["ledger"]]
    unpriced = [c for c in calls if c["cost_usd"] is None]
    (refused,) = [r for r in together["runs"] if r["unpriced"]]
    waits = "; ".join(vn(c["at_s"], 1) for c in refused["ledger"][1:])
    for needle in (f"Cả {len(runs)} lần đạt. {answered} lời gọi trả lời", f"tới ±${vn(spread, 4)}",
                   f"khoá ${vn(DATA['key_charged_usd'], 5)}, sổ ${vn(DATA['ledger_cost_usd'], 5)}", f"thấp hơn sổ **{gap}%**",
                   f"{len(unpriced)}/{len(calls)} lời gọi không có giá", f"(`{refused['commit']}`)",
                   f"Cả {len(unpriced)} đều có host `tier:auto`", f"gửi lại sau {waits} giây",
                   f"dừng sau {vn(refused['seconds'], 1)} giây", f"{len(together['runs']) - 1} lần còn lại",
                   f"Khoá bị tính **${vn(together['key_charged_usd'], 5)}**, sổ ghi **${vn(together['ledger_cost_usd'], 5)}**",
                   f"trong vòng {gap}%", f"Codex {DATA['versions']['codex']}"):
        assert needle in TEXT, needle
    assert all(c["input_tokens"] == c["output_tokens"] == 0 and c["seconds"] < 1 for c in unpriced), "0 token, dưới 1 giây"


def test_the_index_and_the_changelog_point_at_the_report():
    assert "](experiments/codex-loi-goi-do-dang.md)" in (REPO / "docs" / "README.md").read_text(encoding="utf-8")
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "](docs/experiments/codex-loi-goi-do-dang.md)" in changelog and "`unfinished`" in changelog


def test_the_changelog_says_what_followed_the_report():
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    entry = changelog.split("## Lời trả lời rỗng, sự kiện cuối có tên, MCP sau khi server chết", 1)[1].split("\n## ", 1)[0]
    for needle in ("`empty_answer`", "cột `empty`", "`last_event`", "`[DONE]`", "Client MCP", "24/24"):
        assert needle in entry, needle
    assert changelog.index("## Lời trả lời rỗng") < changelog.index("## Cách luồng kết thúc"), "the newest entry comes first"
