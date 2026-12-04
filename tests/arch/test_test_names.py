"""Rules 3 and 4: tests are named for what they check, and they do not pin the README's wording.

A test named after the slice that wrote it says nothing about what it checks, and the next slice edits it. A test that pins a
sentence of the README makes every change to the README a change to the tests. The README's code blocks are checked by
``test_readme_examples``, its links by ``test_docs_links``; no other test opens it.
"""
import re

from archlib import TESTS

SLICE_NAME = re.compile(r"slice_?\d+", re.I)
# reading the text of the repository's README, through a README path constant or a path built from REPO or ROOT
OPENS_README = re.compile(r"\bREADME\.read_text\(|\b(?:REPO|ROOT)\s*/\s*[\"']README\.md[\"']\s*\)\.read_text\(")
MAY_OPEN_README = {"test_readme_examples.py", "test_docs_links.py"}


def all_test_files():
    return sorted(p for p in TESTS.rglob("*.py") if "__pycache__" not in p.parts)


def test_no_test_file_is_named_after_a_slice():
    named = [str(p.relative_to(TESTS)) for p in all_test_files() if SLICE_NAME.search(p.name)]
    assert not named, f"name these after what they check: {named}"


def test_only_the_readme_example_and_link_tests_open_the_readme():
    opening = [p.name for p in all_test_files() if OPENS_README.search(p.read_text(encoding="utf-8")) and p.name not in MAY_OPEN_README]
    assert not opening, f"these tests read the README; check its code in test_readme_examples instead: {opening}"


def test_the_checks_see_a_slice_name_and_a_readme_path():
    assert SLICE_NAME.search("test_slice12_docs.py") and SLICE_NAME.search("test_contract_slice_3.py")
    assert not SLICE_NAME.search("test_docs_cache_rules.py")
    assert OPENS_README.search("text = README" + ".read_text(encoding='utf-8')")
    assert OPENS_README.search("(ROOT / " + "'README.md').read_text()")
    assert not OPENS_README.search('files = {"README.md": "# Demo"}')
    assert not OPENS_README.search('(tree / "README.md").read_text()'), "a README.md made by the test is not the repository's"
    assert not OPENS_README.search('fs.call("get_file_info", path=str(REPO / "README.md"))'), "using the file is not reading it"
