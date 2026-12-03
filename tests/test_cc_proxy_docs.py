"""The proxy report says what the data says: its tables are computed from results.json (costs, cache, hosts, prices recomputed
on one table), its four answers carry the measured numbers, its links point at files that exist, and the README points at it."""
import json
import re
import statistics
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "experiments" / "deepseek-cache-proxy.md"
README = REPO / "README.md"
DATA = json.loads((REPO / "docs" / "experiments" / "cc-proxy" / "results.json").read_text(encoding="utf-8"))
RUNS, PRICES = DATA["runs"], DATA["prices"]
TEXT = DOC.read_text(encoding="utf-8")
ARMS = ("none", "key", "pin")


def vn(x: float, digits: int) -> str:
    return f"{x:.{digits}f}".replace(".", ",")


def arm(name):
    return [r for r in RUNS if r["arm"] == name]


def recost(run, tag):
    p = PRICES[tag]
    return sum(t["input"] * p["prompt"] + t["cache_read"] * p["cache_read"] + t["output"] * p["completion"] for t in run["per_turn"])


def table(header):
    lines = TEXT.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(header))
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


def test_the_arm_table_is_computed_from_the_runs():
    rows = table("| Nhóm | Đạt")
    assert [r[0] for r in rows] == list(ARMS)
    for row, name in zip(rows, ARMS):
        runs = arm(name)
        prompt, read = sum(r["prompt_tokens"] for r in runs), sum(r["cache_read_tokens"] for r in runs)
        expected = [
            name, f"{sum(r['solved'] for r in runs)}/{len(runs)}", f"${vn(sum(r['calls_cost_usd'] for r in runs), 4)}",
            f"${vn(statistics.median(r['calls_cost_usd'] for r in runs), 4)}", f"{vn(sum(r['seconds'] for r in runs), 1)} s",
            str(sum(r["turns"] for r in runs)), f"{vn(read / prompt * 100, 1)}%", str(sum(len(r["cold_turns"]) for r in runs)),
            str(sum(len(r["host_changes"]) for r in runs)), str(len({h for r in runs for h in r["hosts"]})),
            f"${vn(sum(recost(r, 'deepinfra/fp8') for r in runs), 4)}", f"${vn(sum(recost(r, 'sail-research/fp4/us') for r in runs), 4)}",
        ]
        assert row == expected, (name, row, expected)


def test_the_commit_table_is_every_run():
    rows = table("| Commit | none")
    labels = list(dict.fromkeys(r["label"].split(":")[0] for r in RUNS))
    assert [r[0] for r in rows] == [f"`{label}`" for label in labels]
    for row in rows:
        label = row[0].strip("`")
        for cell, name in zip(row[1:], ARMS):
            run = next(r for r in RUNS if r["label"] == f"{label}:{name}")
            assert cell.startswith(f"${vn(run['calls_cost_usd'], 6)} · {round(run['hit_rate'] * 100)}% · {run['turns']} lượt · "), cell
            assert all(host in cell for host in run["hosts"])
            assert ("mất cache" in cell) == bool(run["cold_turns"])


def test_the_recomputed_cost_matches_the_real_one_on_the_pinned_host():
    worst = max(abs(recost(r, "deepinfra/fp8") - r["calls_cost_usd"]) / r["calls_cost_usd"] for r in arm("pin"))
    assert worst <= 0.011 and "không quá 1,1%" in TEXT


def test_the_four_answers_carry_the_measured_numbers():
    cost = {a: sum(r["calls_cost_usd"] for r in arm(a)) for a in ARMS}
    same = {a: sum(recost(r, "deepinfra/fp8") for r in arm(a)) for a in ARMS}
    cold = [(r, n) for r in RUNS for n in r["cold_turns"]]
    with_change = [(r, n) for r, n in cold if n in r["host_changes"]]
    assert len(cold) == 7 and len(with_change) == 3 and all(r["arm"] == "key" for r, _ in with_change)
    assert all(len(r["hosts"]) == 1 and not r["host_changes"] for r in arm("none"))
    for needle in (f"**{vn((1 - cost['pin'] / cost['none']) * 100, 1)}%**", f"**{vn((1 - same['pin'] / same['none']) * 100, 1)}%**",
                   f"{vn((1 - same['pin'] / same['key']) * 100, 1)}%", f"{vn((1 - same['key'] / same['none']) * 100, 1)}%",
                   "Có 7 lượt mất cache. 3 lượt trùng lúc đổi host", "9 host cho 9 lần", "**0 lượt mất cache, 0 lần đổi host** trong 176 lượt"):
        assert needle in TEXT, needle
    sail = sum(recost(r, "sail-research/fp4/us") for r in arm("pin"))
    assert f"khoảng {round((1 - sail / cost['none']) * 100)}%" in TEXT


def test_the_first_call_finding_matches_the_proxy_records():
    pinned = arm("pin")
    assert all(384 <= r["first_turn_cache_read"] <= 512 for r in pinned)
    changes = [r["system_change"] for r in pinned[1:]]
    assert all(c and 2485 <= c["offset"] <= 2486 for c in changes) and "persistent file-based memory" in changes[0]["before"]
    assert len({c["tools_hash"] for r in pinned for c in r["proxy_calls"][:1]}) == 1, "the tools are the same in every run"
    assert "ký tự 2.485" in TEXT and f"{vn(changes[0]['share_same'] * 100, 1)}%" in TEXT and f"({changes[0]['chars']:,} ký tự)".replace(",", ".") in TEXT


def test_the_price_of_pinning_is_stated_as_measured():
    per_turn = {a: sum(r["seconds"] for r in arm(a)) / sum(r["turns"] for r in arm(a)) for a in ARMS}
    for a in ARMS:
        assert vn(per_turn[a], 2) in TEXT, a
    ttfb = {a: statistics.median(c["ttfb"] for r in arm(a) for c in r["proxy_calls"] if c["status"] == 200) for a in ("key", "pin")}
    assert f"{vn(ttfb['pin'], 2)} s (pin)" in TEXT and f"{vn(ttfb['key'], 3)} s (key)" in TEXT
    errors = [(r["label"], c) for r in RUNS for c in r["proxy_calls"] if c["status"] != 200]
    assert len(errors) == 1 and errors[0][1]["status"] == 400 and errors[0][0].startswith("5a72aeb:pin") and "lỗi 400" in TEXT
    assert abs(DATA["key_usage_after"] - DATA["key_usage_before"] - sum(r["calls_cost_usd"] for r in RUNS)) < 1e-6
    assert f"${vn(sum(r['calls_cost_usd'] for r in RUNS), 5)}" in TEXT


def test_the_readme_points_at_the_report_and_nothing_looks_like_a_key():
    readme = README.read_text(encoding="utf-8")
    assert "docs/experiments/deepseek-cache-proxy.md" in readme and "44,9%" in readme and "11,8%" in readme
    key = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}")
    assert not key.search(TEXT) and not key.search(readme)
