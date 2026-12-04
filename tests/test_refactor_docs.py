"""The refactoring report says what the data says: its tables are computed from results.json, its ratios come from the same
runs, each failed run is the one it describes, it answers its questions, and the docs index points at it."""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "experiments" / "refactor-luna.md"
INDEX = REPO / "docs" / "README.md"
TEXT = DOC.read_text(encoding="utf-8")
DATA = json.loads((REPO / "docs" / "experiments" / "refactor" / "results.json").read_text(encoding="utf-8"))
RUNS = DATA["runs"]
NAME = {"luna": "Luna", "deepseek": "DeepSeek"}
LEVELS = ("task", "files", "how")


def vn(x, digits):
    return f"{x:.{digits}f}".replace(".", ",")


def runs(agent, level=None, commit=None):
    return [r for r in RUNS if r["agent"] == agent and (level is None or r["level"] == level) and (commit is None or r["commit"] == commit)]


def total(rs, key):
    return sum(r[key] for r in rs)


def table(header):
    lines = TEXT.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(header))
    out = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        out.append([c.strip() for c in line.strip("|").split("|")])
    return out


def test_the_model_by_level_table_is_computed_from_the_runs():
    rows = table("| Model | Mức | Đạt")
    assert [(r[0], r[1]) for r in rows] == [(NAME[a], lv) for a in NAME for lv in LEVELS]
    for row in rows:
        agent = next(a for a, n in NAME.items() if n == row[0])
        rs = runs(agent, row[1])
        assert row[2:] == [f"{sum(r['solved'] for r in rs)}/{len(rs)}", str(total(rs, "turns")), f"{vn(total(rs, 'seconds'), 0)} s",
                           f"${vn(total(rs, 'calls_cost_usd'), 4)}", str(total(rs, "output_tokens"))], row


def test_the_run_table_is_every_run():
    rows = table("| Model | Mức | `937bd94`")
    assert len(rows) == 6
    for row in rows:
        agent = next(a for a, n in NAME.items() if n == row[0])
        for cell, commit in zip(row[2:], DATA["commits"]):
            (r,) = runs(agent, row[1], commit)
            assert cell == (f"{'đạt' if r['solved'] else 'không'} · {r['turns']} · {vn(r['seconds'], 0)} s · "
                            f"${vn(r['calls_cost_usd'], 5)}"), cell


def test_the_failed_runs_are_the_ones_the_report_describes():
    failed = {(r["agent"], r["level"], r["commit"]) for r in RUNS if not r["solved"]}
    assert failed == {("luna", "files", "937bd94"), ("luna", "how", "937bd94"), ("deepseek", "task", "2ad2b92")}
    (dead,) = runs("luna", "files", "937bd94")
    assert dead["ended"] == "exit 1" and "empty or malformed response" in dead["final_text"] and "Ở lượt thứ 26" in TEXT
    assert len([f for f in dead["grade"]["changed"] if f.startswith("src/")]) == 7 and "sửa đúng 7 tệp" in TEXT
    (asked,) = runs("luna", "how", "937bd94")
    assert asked["turns"] == 2 and "Skill(claude-api)" in asked["final_text"] and asked["grade"]["changed"] == []
    skills = [r for r in runs("luna") if r["tool_counts"].get("Skill")]
    assert f"Luna gọi `Skill` ở {len(skills)}/9 lần chạy" in TEXT and not any(r["tool_counts"].get("Skill") for r in runs("deepseek"))
    (wide,) = runs("deepseek", "task", "2ad2b92")
    g = wide["grade"]
    assert "conftest.py" in g["changed"] and not g["regressions"] and g["commit_tests_passed"] == g["commit_tests_total"] + 1
    assert f"{g['commit_tests_passed']} thay vì {g['commit_tests_total']}" in TEXT


def test_the_ratios_in_the_answers_come_from_the_runs():
    luna, deep = runs("luna"), runs("deepseek")
    for needle in (f"{total(luna, 'turns')} so với {total(deep, 'turns')} lượt",
                   f"rẻ hơn khoảng **{round((1 - total(luna, 'calls_cost_usd') / total(deep, 'calls_cost_usd')) * 100)}%**",
                   f"${vn(total(luna, 'calls_cost_usd'), 4)} so với ${vn(total(deep, 'calls_cost_usd'), 4)}",
                   f"chậm hơn **{vn(total(luna, 'seconds') / total(deep, 'seconds'), 1)} lần**",
                   f"{vn(total(luna, 'seconds') / total(luna, 'turns'), 1)} giây mỗi lượt",
                   f"so với {vn(total(deep, 'seconds') / total(deep, 'turns'), 1)} giây",
                   f"{total(runs('deepseek', 'task'), 'turns')} → {total(runs('deepseek', 'files'), 'turns')} lượt",
                   f"rẻ hơn {round((1 - total(runs('deepseek', 'files'), 'calls_cost_usd') / total(runs('deepseek', 'task'), 'calls_cost_usd')) * 100)}%",
                   f"{total(runs('luna', 'task'), 'turns')} → {total(runs('luna', 'files'), 'turns')} lượt",
                   f"{sum(r['solved'] for r in luna)}/9 so với {sum(r['solved'] for r in deep)}/9",
                   f"nhanh gấp khoảng {vn((total(luna, 'seconds') / total(luna, 'turns')) / (total(deep, 'seconds') / total(deep, 'turns')), 1)} lần"):
        assert needle in TEXT, needle
    (lh,) = runs("luna", "how", "789f9f0")
    (dh,) = runs("deepseek", "how", "789f9f0")
    assert f"Luna {lh['turns']} lượt và ${vn(lh['calls_cost_usd'], 4)}" in TEXT and f"DeepSeek {dh['turns']} lượt" in TEXT


def test_the_report_answers_its_questions_and_the_index_points_at_it():
    for needle in ("**1. Luna có làm refactor được không? Được.**", "**2. Cần cầm tay chỉ việc đến đâu?", "**3. So với DeepSeek?**",
                   "## Khuyến nghị", "## Giới hạn", "--disallowedTools Skill", "GIT_CONFIG_COUNT"):
        assert needle in TEXT, needle
    assert "experiments/refactor-luna.md" in INDEX.read_text(encoding="utf-8")
