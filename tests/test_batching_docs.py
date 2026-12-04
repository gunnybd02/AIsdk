"""The batching report says what the data says: its tables are computed from results.json, its ratios and spreads come from the
same runs, it answers its questions, and the docs index points at it."""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "experiments" / "gop-luot.md"
INDEX = REPO / "docs" / "README.md"
TEXT = DOC.read_text(encoding="utf-8")
DATA = json.loads((REPO / "docs" / "experiments" / "batching" / "results.json").read_text(encoding="utf-8"))
RUNS = DATA["runs"]
NAME = {"plain": "không nhắc", "batch": "có nhắc"}


def vn(x, digits):
    return f"{x:.{digits}f}".replace(".", ",")


def runs(group, rep=None):
    return [r for r in RUNS if r["group"] == group and (rep is None or r["rep"] == rep)]


def total(group, key, rep=None):
    return sum(r[key] for r in runs(group, rep))


def table(header):
    lines = TEXT.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(header))
    out = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        out.append([c.strip() for c in line.strip("|").split("|")])
    return out


def per_tool_turn(rs):
    b = [r["batching"] for r in rs]
    return sum(x["tool_calls"] for x in b) / sum(x["tool_turns"] for x in b)


def multi_edit_share(rs):
    b = [r["batching"] for r in rs]
    return sum(x["multi_edit_turns"] for x in b) / sum(x["edit_turns"] for x in b) * 100


def test_the_group_table_is_computed_from_the_runs():
    rows = table("| Nhóm | Lần | Đạt")
    assert [(r[0], r[1]) for r in rows] == [(NAME[g], str(rep)) for g in ("plain", "batch") for rep in (1, 2)]
    for row in rows:
        group = next(g for g, n in NAME.items() if n == row[0])
        rs = runs(group, int(row[1]))
        b = [r["batching"] for r in rs]
        assert row[2:] == [f"{sum(r['solved'] for r in rs)}/{len(rs)}", f"${vn(sum(r['calls_cost_usd'] for r in rs), 4)}",
                           f"{vn(sum(r['seconds'] for r in rs), 0)} s", str(sum(r['turns'] for r in rs)), vn(per_tool_turn(rs), 2),
                           f"{vn(multi_edit_share(rs), 0)}%", str(sum(x['test_runs'] for x in b)),
                           str(sum(r['output_tokens'] for r in rs)),
                           f"{vn(sum(r['cache_read_tokens'] for r in rs) / sum(r['prompt_tokens'] for r in rs) * 100, 1)}%"], row


def test_the_commit_table_is_every_run():
    rows = table("| Commit | Không nhắc, lần 1")
    assert [r[0].strip("`") for r in rows] == DATA["commits"]
    for row in rows:
        commit = row[0].strip("`")
        for cell, (group, rep) in zip(row[1:], [("plain", 1), ("plain", 2), ("batch", 1), ("batch", 2)]):
            r = next(x for x in runs(group, rep) if x["commit"] == commit)
            assert cell == f"{r['turns']} · ${vn(r['calls_cost_usd'], 5)}", cell


def test_the_totals_ratios_and_spreads_in_the_text_come_from_the_runs():
    def less(key):
        return vn((1 - total("batch", key) / total("plain", key)) * 100, 1)

    def spread(group, key):
        a, b = total(group, key, 1), total(group, key, 2)
        return abs(a - b) / ((a + b) / 2) * 100

    for needle in (f"{total('plain', 'turns')} → {total('batch', 'turns')}, ít hơn **{less('turns')}%**",
                   f"${vn(total('plain', 'calls_cost_usd'), 4)} → ${vn(total('batch', 'calls_cost_usd'), 4)}, rẻ hơn **{less('calls_cost_usd')}%**",
                   f"nhanh hơn **{less('seconds')}%**", f"Token ra:** ít hơn {less('output_tokens')}%",
                   f"từ {vn(per_tool_turn(runs('plain')), 2)} lên **{vn(per_tool_turn(runs('batch')), 2)}**",
                   f"từ {vn(multi_edit_share(runs('plain')), 0)}% lên **{vn(multi_edit_share(runs('batch')), 0)}%**",
                   f"chênh nhau {vn(spread('plain', 'calls_cost_usd'), 1)}%",
                   f"chênh nhau tới {round(spread('batch', 'turns'))}–{round(spread('plain', 'turns'))}% số lượt",
                   f"{vn(total('batch', 'seconds') / total('batch', 'turns'), 1)} giây mỗi",
                   f"so với {vn(total('plain', 'seconds') / total('plain', 'turns'), 1)} giây",
                   f"từ {round(total('plain', 'calls_cost_usd') / total('plain', 'turns') * 1e6)} lên "
                   f"{round(total('batch', 'calls_cost_usd') / total('batch', 'turns') * 1e6)} phần triệu đô",
                   f"{sum(r['solved'] for r in RUNS)}/{len(RUNS)} lần chạy đều đạt"):
        assert needle in TEXT, needle
    turns = {c: [sum(r["turns"] for r in runs(g) if r["commit"] == c) for g in ("plain", "batch")] for c in DATA["commits"]}
    cost = {c: [sum(r["calls_cost_usd"] for r in runs(g) if r["commit"] == c) for g in ("plain", "batch")] for c in DATA["commits"]}
    assert f"Ít lượt hơn ở {sum(b < p for p, b in turns.values())}/8 commit" in TEXT
    assert f"Chỉ rẻ hơn ở {sum(b < p for p, b in cost.values())}/8 commit" in TEXT
    for commit in ("e9c3961", "7517b0d"):
        assert cost[commit][1] > cost[commit][0], commit
    ranges = {g: sorted(total(g, "turns", rep) for rep in (1, 2)) for g in ("plain", "batch")}
    assert f"nhóm có nhắc {ranges['batch'][0]}–{ranges['batch'][1]} lượt, nhóm không nhắc {ranges['plain'][0]}–{ranges['plain'][1]} lượt" in TEXT
    assert ranges["batch"][1] < ranges["plain"][0], "the two ranges do not overlap"


def test_the_report_answers_its_questions_names_the_sentence_and_the_index_points_at_it():
    for needle in ("**1. Model có làm theo không?", "**2. Có bớt lượt không?", "**3. Có rẻ hơn không?", "**4. Có nhanh hơn không? Không.**",
                   "**5. Có làm sai thêm không? Không.**", "## Khuyến nghị", "## Giới hạn", DATA["groups"]["batch"]):
        assert needle in TEXT, needle
    assert "experiments/gop-luot.md" in INDEX.read_text(encoding="utf-8")
