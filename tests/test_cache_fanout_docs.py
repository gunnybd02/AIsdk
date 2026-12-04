"""The fan-out report says what its data says: the table by way, the counts and the probe numbers are computed from
results.json, and the docs index and the changelog point at it."""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "experiments" / "cache-khi-toa-ra.md"
TEXT = DOC.read_text(encoding="utf-8")
DATA = json.loads((REPO / "docs" / "experiments" / "cache-fanout" / "results.json").read_text(encoding="utf-8"))
BATCHES = DATA["batches"]
RUNS = [r for b in BATCHES for r in b["runs"]]


def vn(x, digits):
    return f"{x:.{digits}f}".replace(".", ",")


def table():
    lines = TEXT.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("| Cách | Đạt"))
    return [[c.strip() for c in line.strip("|").split("|")] for line in lines[start + 2:start + 5]]


def test_the_table_is_computed_from_the_batches():
    for row in table():
        batches = [b for b in BATCHES if b["way"] == row[0]]
        runs = [r for b in batches for r in b["runs"]]
        prefill, cached = sum(r["prefill_tokens"] for r in runs), sum(r["cache_read_tokens"] for r in runs)
        cost, key = sum(b["ledger_cost_usd"] for b in batches), sum(b["key_charged_usd"] for b in batches)
        assert abs(cost - key) < 1e-5
        assert row[1:] == [f"{sum(r['solved'] for r in runs)}/{len(runs)}", str(sum(r["calls"] for r in runs)),
                           str(sum(r["empty"] for r in runs)), f"{vn(cached / prefill * 100, 1)}%",
                           f"{sum(r['first_cached_tokens'] for r in runs)}/{sum(r['first_input_tokens'] for r in runs)}",
                           f"${vn(cost, 5)}"], row


def test_the_counts_and_probes_in_the_text_come_from_the_results():
    firsts = []
    for r in RUNS:
        index = next(i for i, c in enumerate(r["ledger"]) if c["status"] < 400 and c["input_tokens"])
        firsts.append(index)
    probes = DATA["probes"]
    plain, codex = probes["plain_shared_prompt"], probes["codex_first_requests"]
    lost = [r for r in RUNS if not r["solved"]]
    for needle in (f"{sum(r['solved'] for r in RUNS)}/{len(RUNS)} lần đạt", f"Có {sum(r['empty'] for r in RUNS)} lời từ chối rỗng",
                   f"`{lost[0]['commit']}`", f"đạt {lost[0]['grade']['commit_tests_passed']}/{lost[0]['grade']['commit_tests_total']} test",
                   f"{sum(i == 0 for i in firsts)} lời gọi đầu không bị từ chối", f"{sum(i > 0 for i in firsts)} lời gọi đầu có đọc",
                   f"prompt đơn giản {plain[1]['input_tokens']} token", f"đọc {plain[1]['cached_tokens']} token từ cache",
                   f"lần thử thứ {codex[1]['attempts']}", f"giống nhau {probes['codex_prompt']['first_difference_chars']} ký tự",
                   f"`stream_max_retries = {DATA['stream_retries']}`", f"Codex {DATA['codex']}", f"{len(BATCHES)} lượt, {len(RUNS)} lần chạy"):
        assert needle in TEXT, needle


def test_the_index_and_the_changelog_point_at_the_report():
    assert "](experiments/cache-khi-toa-ra.md)" in (REPO / "docs" / "README.md").read_text(encoding="utf-8")
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "](docs/experiments/cache-khi-toa-ra.md)" in changelog
    assert changelog.index("## Khoá cache theo nhóm") < changelog.index("## Lời trả lời rỗng"), "the newest entry comes first"
