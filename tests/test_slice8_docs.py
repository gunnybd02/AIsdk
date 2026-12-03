"""The slice 8 docs say what the code does: the ADR's rule tables are the rules in ``rules.json``, its live numbers hold together,
its links point at files that exist, the README names the new pieces, and nothing in them looks like a key."""
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
README = REPO / "README.md"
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


def test_relative_links_in_the_readme_and_the_adr_point_at_files_that_exist():
    for doc in (README, ADR):
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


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


def test_the_readme_names_slice_8_the_adr_the_license_and_the_new_pieces():
    text = README.read_text(encoding="utf-8")
    for needle in ("Lát 1 đến 8", "Lát 8, cache theo họ model", "0008-cache-theo-ho-model.md", "LICENSE.txt", "ServedByChanged",
                   "prompt_cache_key", "pydantic<3"):
        assert needle in text, needle
    assert "Chưa có tệp LICENSE" not in text


def test_nothing_in_the_new_docs_or_live_tests_looks_like_a_key():
    pattern = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}")
    for path in (README, ADR, REPO / "tests" / "live" / "test_cache_live.py"):
        assert not pattern.search(path.read_text(encoding="utf-8")), path
