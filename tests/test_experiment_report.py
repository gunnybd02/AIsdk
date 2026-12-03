"""The experiment report says what the saved patches show: the size of each diff, the attempts, and a total that adds up."""
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FOLDER = REPO / "docs" / "experiments"
REPORT = FOLDER / "deepseek-max-tokens.md"
sys.path.insert(0, str(REPO / "tests" / "experiments"))
import implementer as im  # noqa: E402


def rows():
    """The result table: one dict per attempt."""
    lines = [line for line in REPORT.read_text(encoding="utf-8").splitlines() if re.match(r"^\| \d \|", line)]
    out = []
    for line in lines:
        cells = [c.strip().replace("*", "") for c in line.strip("|").split("|")]
        added, removed = (int(x) for x in cells[12].split(" / "))
        out.append({"attempt": int(cells[0]), "host": cells[1], "stop": cells[3], "run_tests": int(cells[6]),
                    "cost": float(cells[7].lstrip("$")), "acceptance": cells[9], "failed": int(cells[10]),
                    "files": int(cells[11]), "added": added, "removed": removed})
    return out


def test_the_table_has_the_four_attempts_with_every_column():
    table = rows()
    assert [r["attempt"] for r in table] == [1, 2, 3, 4]
    assert [r["host"] for r in table] == ["Sail", "Sail", "Sail", "DeepInfra"]
    assert all(re.fullmatch(r"\d+/17", r["acceptance"]) for r in table)


def test_the_size_of_every_diff_in_the_table_is_the_size_of_the_saved_patch():
    for row in rows():
        patch = (FOLDER / f"attempt-{row['attempt']}.patch").read_text(encoding="utf-8")
        assert im.patch_size(patch) == (row["files"], row["added"], row["removed"]), row["attempt"]


def test_the_total_cost_is_the_sum_of_the_attempts():
    total = sum(r["cost"] for r in rows())
    assert f"${total:.4f}" == "$0.0715" and "$0.0715" in REPORT.read_text(encoding="utf-8")


def test_an_attempt_that_changed_nothing_has_an_empty_patch_and_the_others_do_not():
    for row in rows():
        size = (FOLDER / f"attempt-{row['attempt']}.patch").stat().st_size
        assert (size == 0) == (row["files"] == 0)


def test_the_patches_touch_only_the_copy_and_hold_no_key():
    for patch in FOLDER.glob("attempt-*.patch"):
        text = patch.read_text(encoding="utf-8")
        assert not re.search(r"sk-or-v1-|sk-[A-Za-z0-9]{20,}|ghp_", text)
        for header in re.findall(r"^diff -ruN .* (\S+) (\S+)$", text, re.M):
            assert header[0].startswith("pristine/") and header[1].startswith("changed/")


def test_the_report_links_to_the_spec_the_harness_and_the_patches():
    text = REPORT.read_text(encoding="utf-8")
    for target in re.findall(r"\]\(([^)#]+)\)", text):
        assert (REPORT.parent / target).exists(), target
