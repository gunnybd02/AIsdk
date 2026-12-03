"""The GPT-6 Luna report says what the data says: its tables are computed from the result files, its ratios against DeepSeek come
from the earlier experiments' files, it answers the four questions, and the README points at it."""
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "experiments" / "gpt6-luna.md"
README = REPO / "README.md"
TEXT = DOC.read_text(encoding="utf-8")
DATA = json.loads((REPO / "docs" / "experiments" / "luna" / "results.json").read_text(encoding="utf-8"))
ASSIST = json.loads((REPO / "docs" / "experiments" / "luna" / "assistant.json").read_text(encoding="utf-8"))
DEEPSEEK = json.loads((REPO / "docs" / "experiments" / "cc-replay" / "results.json").read_text(encoding="utf-8"))["runs"][:8]
PINNED = [r for r in json.loads((REPO / "docs" / "experiments" / "cc-proxy" / "results.json").read_text(encoding="utf-8"))["runs"]
          if r["arm"] == "pin"][:8]
VARIANTS = (("low", False, "low"), ("high", False, "high"), ("low", True, "low+hints"))


def vn(x, digits):
    return f"{x:.{digits}f}".replace(".", ",")


def runs(effort, hints):
    return [r for r in DATA["runs"] if r["effort"] == effort and r["hints"] == hints]


def table(header):
    lines = TEXT.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(header))
    out = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        out.append([c.strip() for c in line.strip("|").split("|")])
    return out


def test_links_exist():
    for doc in (DOC, README):
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


def test_the_variant_table_is_computed_from_the_runs():
    rows = table("| Nhóm | Đạt")
    assert [r[0] for r in rows] == [name for _, _, name in VARIANTS]
    for row, (effort, hints, _) in zip(rows, VARIANTS):
        rs = runs(effort, hints)
        prompt, read = sum(r["prompt_tokens"] for r in rs), sum(r["cache_read_tokens"] for r in rs)
        assert row[1:] == [f"{sum(r['solved'] for r in rs)}/{len(rs)}", f"${vn(sum(r['calls_cost_usd'] for r in rs), 6)}",
                           f"{vn(sum(r['seconds'] for r in rs), 1)} s", str(sum(r["turns"] for r in rs)),
                           str(sum(r["output_tokens"] for r in rs)), f"{vn(read / prompt * 100, 1)}%",
                           f"${vn(sum(r['claude_code_cost_usd'] for r in rs), 2)}"], row


def test_the_commit_table_is_every_run():
    rows = table("| Commit | low | high")
    assert [r[0].strip("`") for r in rows] == DATA["commits"]
    for row in rows:
        for cell, (effort, hints, _) in zip(row[1:], VARIANTS):
            r = next(x for x in runs(effort, hints) if x["commit"] == row[0].strip("`"))
            assert cell == f"{r['turns']} · {vn(r['seconds'], 1)} s · ${vn(r['calls_cost_usd'], 6)}", cell


def test_the_assistant_table_is_the_assistant_runs():
    rows = table("| Commit | Cách | Đạt")
    assert len(rows) == len(ASSIST["runs"]) == 4
    for row, r in zip(rows, ASSIST["runs"]):
        assert row[0].strip("`") == r["commit"] and ("một mình" in row[1]) == (r["mode"] == "alone")
        assert row[2] == ("có" if r["solved"] else "không") and row[3] == f"{vn(r['seconds'], 1)} s"
        assert row[4:] == [f"${vn(r['cost_usd'], 6)}", f"${vn(r['claude_cost_usd'], 6)}",
                           f"${vn(r['luna_cost_usd'], 6)}" if r["luna_cost_usd"] else "$0"]


def test_the_ratios_in_the_answers_come_from_the_files():
    low, high, hints = (runs(e, h) for e, h, _ in VARIANTS)
    cost = lambda rs: sum(r["calls_cost_usd"] for r in rs)  # noqa: E731
    secs = lambda rs: sum(r["seconds"] for r in rs)  # noqa: E731
    turns = lambda rs: sum(r["turns"] for r in rs)  # noqa: E731
    checks = {
        f"khoảng **{round((1 - cost(low) / cost(DEEPSEEK)) * 100)}%**": None,
        f"khoảng {round((1 - cost(low) / cost(PINNED)) * 100)}%": None,
        f"**chậm hơn khoảng {vn(secs(low) / secs(DEEPSEEK), 1)} lần**": None,
        f"{vn(secs(low) / turns(low), 1)} giây mỗi lượt": None,
        f"so với {vn(secs(DEEPSEEK) / turns(DEEPSEEK), 1)} giây": None,
        f"chỉ khác {vn((1 - cost(high) / cost(low)) * 100, 1)}%": None,
        f"nhiều hơn {vn((sum(r['output_tokens'] for r in high) / sum(r['output_tokens'] for r in low) - 1) * 100, 1)}%": None,
        f"rẻ hơn **{round((1 - cost(hints) / cost(low)) * 100)}%**": None,
        f"nhanh hơn {round((1 - secs(hints) / secs(low)) * 100)}%": None,
        f"ít lượt hơn {round((1 - turns(hints) / turns(low)) * 100)}%": None,
        f"khoảng {int(sum(r['claude_code_cost_usd'] for r in low) / cost(low))} lần": None,
    }
    for needle in checks:
        assert needle in TEXT, needle
    a = ASSIST["runs"]
    for alone, lead in ((a[0], a[1]), (a[2], a[3])):
        assert f"**{vn((1 - lead['cost_usd'] / alone['cost_usd']) * 100, 1)}%**" in TEXT
        assert f"**{vn(lead['seconds'] / alone['seconds'], 1)} lần**" in TEXT


def test_the_report_answers_the_four_questions_and_names_the_pitfalls():
    for needle in ("**1. Làm việc được không? Được.**", "**2. Effort nào? `low` là đủ.**", "**3. Có cần cầm tay chỉ việc không?",
                   "**4. Làm phụ tá cho Claude được không?", "`model: openai/gpt-6-luna`", "`model: haiku`", "Deferred custom tools",
                   "## Khuyến nghị", "## Giới hạn", "24/24"):
        assert needle in TEXT, needle


def test_the_readme_points_at_the_report_and_nothing_looks_like_a_key():
    readme = README.read_text(encoding="utf-8")
    assert "docs/experiments/gpt6-luna.md" in readme
    key = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}")
    assert not key.search(TEXT) and not key.search(readme)
