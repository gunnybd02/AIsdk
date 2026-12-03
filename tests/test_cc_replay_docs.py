"""The replay report says what the data says: its table is the nine runs of results.json, its totals and ratios are computed from
them, its links point at files that exist, and the README points at it."""
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "experiments" / "deepseek-claude-code.md"
README = REPO / "README.md"
DATA = json.loads((REPO / "docs" / "experiments" / "cc-replay" / "results.json").read_text(encoding="utf-8"))
RUNS = DATA["runs"]
TEXT = DOC.read_text(encoding="utf-8")


def vn(x: float, digits: int) -> str:
    return f"{x:.{digits}f}".replace(".", ",")


def rows() -> list[list[str]]:
    lines = TEXT.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("| Lần | Commit"))
    out = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        out.append([c.strip() for c in line.strip("|").split("|")])
    return out


def test_links_point_at_files_that_exist():
    for doc in (DOC, README):
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


def test_the_table_is_the_nine_runs_of_the_results():
    table = rows()
    assert len(table) == len(RUNS) == 9
    for i, (row, r) in enumerate(zip(table, RUNS), 1):
        g = r["grade"]
        n, label, _, lines, tests, turns, secs, looks, files, ctx, hit, cold, cost, cc = row
        assert (int(n), label) == (i, f"`{r['label']}`")
        assert int(lines) == r["source_lines"] and tests == f"{g['commit_tests_passed']}/{g['commit_tests_total']}"
        assert int(turns) == r["turns"] and secs == f"{vn(r['seconds'], 1)} s" and int(looks) == r["looks_before_first_edit"]
        assert files.startswith(f"{round(g['src_recall'] * len(g['expected_src']))}/{len(g['expected_src'])}")
        assert ("thừa" in files) == (g["src_precision"] < 1)
        assert int(ctx) == max(t["prompt"] for t in r["per_turn"]) and hit == f"{round(r['hit_rate'] * 100)}%"
        assert cold == (", ".join(map(str, r["cold_turns"])) or "—")
        assert cost == f"${vn(r['calls_cost_usd'], 6)}" and cc == f"${vn(r['claude_code_cost_usd'], 6)[:5]}"


def test_the_totals_and_ratios_in_the_text_are_computed_from_the_runs():
    prompt = sum(r["prompt_tokens"] for r in RUNS)
    read = sum(r["cache_read_tokens"] for r in RUNS)
    calls = sum(r["calls_cost_usd"] for r in RUNS)
    claude_code = sum(r["claude_code_cost_usd"] for r in RUNS)
    seconds = sum(r["seconds"] for r in RUNS)
    for needle in (f"{sum(r['turns'] for r in RUNS)} lượt", f"{vn(seconds, 1)} giây", f"{prompt:,}".replace(",", "."),
                   f"{read:,}".replace(",", "."), f"**{round(read / prompt * 100)}%**", f"${vn(calls, 4)}",
                   f"${vn(DATA['total_cost_usd'], 4)}", f"${vn(claude_code, 2)}", f"**{vn(claude_code / calls, 1)} lần**",
                   f"{round((calls / DATA['total_cost_usd'] - 1) * 100)}%", "9/9", "109 test"):
        assert needle in TEXT, needle
    assert sum(r["grade"]["commit_tests_total"] for r in RUNS[:8]) == 109 and all(r["solved"] for r in RUNS)


def test_the_cache_findings_match_the_calls():
    cold = [t["cost"] for r in RUNS for t in r["per_turn"] if t["number"] in r["cold_turns"]]
    first = [r["per_turn"][0] for r in RUNS]
    assert len(cold) == 3 and f"${vn(sum(cold), 4)}" in TEXT
    assert all(t["cache_read"] <= 512 for t in first), "no run started with a warm cache"
    assert f"${vn(sum(t['cost'] for t in first), 4)}" in TEXT
    worst = RUNS[7]
    share = sum(t["cost"] for t in worst["per_turn"] if t["number"] in worst["cold_turns"]) / worst["calls_cost_usd"]
    assert f"khoảng {round(share * 100)}%" in TEXT


def test_the_rerun_spread_is_stated_as_measured():
    a, b = RUNS[1], RUNS[8]
    assert a["commit"] == b["commit"] == "5a72aeb"
    for needle in (f"{a['turns']} lượt, {vn(a['seconds'], 1)} giây, ${vn(a['calls_cost_usd'], 4)}",
                   f"{b['turns']} lượt, {vn(b['seconds'], 1)} giây, ${vn(b['calls_cost_usd'], 4)}",
                   f"khoảng {vn(a['calls_cost_usd'] / b['calls_cost_usd'], 1)} lần"):
        assert needle in TEXT, needle


def test_the_readme_points_at_the_report_with_its_numbers_and_nothing_looks_like_a_key():
    readme = README.read_text(encoding="utf-8")
    assert "docs/experiments/deepseek-claude-code.md" in readme and "$0,1448" in readme and "$5,87" in readme
    key = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}")
    assert not key.search(TEXT) and not key.search(readme)
