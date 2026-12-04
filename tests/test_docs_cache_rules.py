"""ADR 0008 (prompt cache by model family) says what the code does: its rule tables are the rules in ``rules.json``, and its live
numbers hold together."""
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ADR = REPO / "docs" / "adr" / "0008-cache-theo-ho-model.md"
RULES = json.loads((REPO / "src" / "aisdk" / "core" / "cache" / "rules.json").read_text(encoding="utf-8"))


def table(text: str, header: str) -> list[list[str]]:
    """The rows of the markdown table whose header row starts with ``header``."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(header))
    rows = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def money(cell: str) -> float:
    return float(re.search(r"\$([0-9,]+)", cell).group(1).replace(",", "."))


def test_the_family_table_is_the_families_of_rules_json_in_order():
    rows = table(ADR.read_text(encoding="utf-8"), "| Họ (`match`)")
    assert len(rows) == len(RULES["families"])
    for row, family in zip(rows, RULES["families"]):
        match, via, kind, most, ttls = row
        assert match == family["match"] and kind == family["kind"] and int(most) == family["max_breakpoints"]
        assert via == (", ".join(family["via"]) if "via" in family else "mọi nhà cung cấp")
        assert ttls == (", ".join(family["ttls"]) if "ttls" in family else "—")


def test_the_provider_table_is_the_providers_of_rules_json():
    rows = table(ADR.read_text(encoding="utf-8"), "| Nhà cung cấp | Kiểu")
    assert {name: kind for name, kind in rows} == {name: rule["kind"] for name, rule in RULES["providers"].items()}
    assert RULES["version"] == 2


def test_the_live_numbers_hold_together():
    rows = table(ADR.read_text(encoding="utf-8"), "| Ca | Lượt")
    claude = [r for r in rows if r[0] == "Claude Haiku có dấu"]
    plain = next(r for r in rows if r[0].startswith("Claude Haiku không dấu"))
    deepseek = [r for r in rows if r[0].startswith("DeepSeek")]
    first, second, unmarked = money(claude[0][4]), money(claude[1][4]), money(plain[4])
    assert int(claude[0][3]) > 5000 and int(claude[1][2]) > 5000 and plain[2] == plain[3] == "0"
    assert 9.5 < first / second < 10.5, "the ADR says the second call is about 10 times cheaper"
    assert 0.20 < first / unmarked - 1 < 0.24, "and the first about 22% dearer than without marks"
    assert unmarked / second > 8
    assert [int(r[2]) for r in deepseek] == [0, 3456, 3456] and money(deepseek[1][4]) < money(deepseek[0][4])
    text = ADR.read_text(encoding="utf-8")
    for needle in ("0, 5441, 5592", "5441, 151, 67", "$0,00090238995", "Wafer", "ServedByChanged(step, before, after)"):
        assert needle in text, needle


def test_the_adr_names_the_three_axes_the_documented_facts_and_its_limits():
    text = ADR.read_text(encoding="utf-8")
    for needle in ("Kiểu API", "Họ model", "Host", "sticky", "provider.order", "prompt_cache_key", '"ttl": "1h"',
                   "Dấu trên định nghĩa công cụ không được gửi", "Đánh đổi", "Chưa có ca chạy thật với API Anthropic"):
        assert needle in text, needle
