"""The harness report and ADR 0012 say what the data says: their tables and ratios are computed from results.json, the grading
rule they state is the one the results test uses, and the docs index points at both."""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "experiments" / "harness-qua-aisdk.md"
ADR = REPO / "docs" / "adr" / "0012-lop-giua-harness-provider.md"
INDEX = REPO / "docs" / "README.md"
TEXT = DOC.read_text(encoding="utf-8")
ADR_TEXT = ADR.read_text(encoding="utf-8")
DATA = json.loads((REPO / "docs" / "experiments" / "harnesses" / "results.json").read_text(encoding="utf-8"))
RUNS = DATA["runs"]
NAMES = {"luna-codex": ("Luna", "Codex"), "luna-cli": ("Luna", "Claude Code"), "deepseek-dsh": ("DeepSeek", "dsh"),
         "deepseek-cli": ("DeepSeek", "Claude Code")}
FLAKY = "tests/test_mcp.py::test_a_server_that_dies_in_the_middle_of_a_call_turns_the_call_into_an_error"


def vn(x, digits):
    return f"{x:.{digits}f}".replace(".", ",")


def arm(name):
    return [r for r in RUNS if r["arm"] == name]


def total(name, key):
    return sum(r[key] for r in arm(name))


def fair(run):
    g = run["grade"]
    return g["commit_tests_passed"] >= g["commit_tests_total"] > 0 and not [x for x in g["regressions"] if x != FLAKY]


def table(header):
    lines = TEXT.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(header))
    out = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        out.append([c.strip() for c in line.strip("|").split("|")])
    return out


def test_the_arm_table_is_computed_from_the_runs():
    rows = table("| Model | Harness | Đạt")
    assert [(r[0], r[1]) for r in rows] == list(NAMES.values())
    for row, name in zip(rows, NAMES):
        rs = arm(name)
        assert row[2:] == [f"{sum(fair(r) for r in rs)}/11", f"{sum(r['solved'] for r in rs)}/11", str(total(name, "calls")),
                           str(total(name, "prefill_tokens")), str(total(name, "fresh_tokens")), str(total(name, "output_tokens")),
                           f"${vn(total(name, 'cost_usd'), 4)}", f"{vn(total(name, 'seconds'), 0)} s",
                           vn(total(name, "seconds") / total(name, "calls"), 1)], row


def test_the_commit_table_is_every_run():
    rows = table("| Commit | Luna · Codex")
    assert [r[0].strip("`") for r in rows] == DATA["commits"]
    for row in rows:
        for cell, name in zip(row[1:], NAMES):
            (r,) = [x for x in arm(name) if x["commit"] == row[0].strip("`")]
            assert cell == f"{r['calls']} · {vn(r['seconds'], 0)} s · ${vn(r['cost_usd'], 5)}", cell


def test_the_ratios_in_the_report_and_the_adr_come_from_the_runs():
    codex_cost, cli_cost = total("luna-codex", "cost_usd"), total("luna-cli", "cost_usd")
    priced = total("luna-codex", "calls") - total("luna-codex", "unpriced")
    estimate = codex_cost / priced * total("luna-codex", "calls")
    less = round((1 - codex_cost / cli_cost) * 100)
    faster = round((1 - total("luna-codex", "seconds") / total("luna-cli", "seconds")) * 100)
    prefill = vn(total("luna-cli", "prefill_tokens") / total("luna-codex", "prefill_tokens"), 1)
    for needle in (f"Rẻ hơn **{less}%**", f"${vn(codex_cost, 4)} so với ${vn(cli_cost, 4)}",
                   f"khoảng ${vn(estimate, 4)}, vẫn rẻ hơn **{round((1 - estimate / cli_cost) * 100)}%**",
                   f"Nhanh hơn **{faster}%**", f"ít hơn **{prefill} lần**",
                   f"{round(total('luna-codex', 'prefill_tokens') / total('luna-codex', 'calls'))} token mỗi lời gọi, so với "
                   f"{round(total('luna-cli', 'prefill_tokens') / total('luna-cli', 'calls'))}",
                   f"ít hơn **{vn(total('luna-cli', 'output_tokens') / total('luna-codex', 'output_tokens'), 1)} lần** token",
                   f"dsh rẻ hơn **{round((1 - total('deepseek-dsh', 'cost_usd') / total('deepseek-cli', 'cost_usd')) * 100)}%**",
                   f"nhanh hơn **{round((1 - total('deepseek-dsh', 'seconds') / total('deepseek-cli', 'seconds')) * 100)}%**",
                   f"nhiều lời gọi hơn **{round((total('deepseek-dsh', 'calls') / total('deepseek-cli', 'calls') - 1) * 100)}%**",
                   f"{total('luna-codex', 'unpriced')}/{total('luna-codex', 'calls')} lời gọi của Codex"):
        assert needle in TEXT, needle
    for needle in (f"rẻ hơn **{less}%**", f"nhanh hơn **{faster}%**", f"ít hơn {prefill} lần",
                   f"{total('luna-codex', 'unpriced')}/{total('luna-codex', 'calls')} lời gọi của Codex"):
        assert needle in ADR_TEXT, needle


def test_the_grading_the_report_states_is_the_one_applied():
    assert "10/24 lần" in TEXT and "420 so với 419" in TEXT and FLAKY.split("::")[1][:40] in TEXT
    assert all(fair(r) for r in RUNS) and "44 lần chạy" in ADR_TEXT


def test_the_adr_names_the_three_wires_and_how_to_add_a_harness_and_the_index_points_at_both():
    for needle in ("`/v1/messages`", "`/v1/chat/completions`", "`/v1/responses`", "`service_tier`", "## Thêm một harness mới",
                   "`wire_of`", "`rewrite`", "`AnswerReader`", "## Đánh đổi", "## Giới hạn"):
        assert needle in ADR_TEXT, needle
    for needle in ("## Trả lời", "## Khuyến nghị", "## Giới hạn", "network_access"):
        assert needle in TEXT, needle
    index = INDEX.read_text(encoding="utf-8")
    assert "adr/0012-lop-giua-harness-provider.md" in index and "experiments/harness-qua-aisdk.md" in index
