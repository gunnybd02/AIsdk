"""The docs hold together: every relative link in a Markdown file of the repository points at a file that exists, and nothing
in the docs, the examples, the live tests or the experiments looks like a key.

One test for the whole repository, so a new document is checked the day it is written, without a test of its own.
"""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LINK = re.compile(r"\]\((?!https?:|mailto:|#)([^)#\s]+)")
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")


def markdown_files() -> list[Path]:
    files = [REPO / "README.md", REPO / "CHANGELOG.md", *(REPO / "docs").rglob("*.md"), *(REPO / "examples").rglob("*.md")]
    return sorted(set(files))


def written_files() -> list[Path]:
    """What people write and could paste a key into: docs, examples, live tests, experiments, the test servers."""
    found = [*markdown_files()]
    for folder in ("docs", "examples", "tests/live", "tests/experiments", "tests/servers"):
        found += [p for p in (REPO / folder).rglob("*") if p.is_file() and p.suffix in {".md", ".json", ".patch", ".py", ".toml"}]
    return sorted(set(found))


def broken_links(doc: Path) -> list[str]:
    return [target for target in LINK.findall(doc.read_text(encoding="utf-8")) if not (doc.parent / target).exists()]


def test_every_relative_link_in_the_markdown_files_points_at_a_file_that_exists():
    broken = {str(doc.relative_to(REPO)): bad for doc in markdown_files() if (bad := broken_links(doc))}
    assert not broken, broken


def test_nothing_written_in_the_repository_looks_like_a_key():
    leaks = [str(p.relative_to(REPO)) for p in written_files() if KEY.search(p.read_text(encoding="utf-8", errors="replace"))]
    assert not leaks, leaks


def test_the_checks_see_a_broken_link_and_a_key(tmp_path):
    doc = tmp_path / "a.md"
    (tmp_path / "there.md").write_text("x", encoding="utf-8")
    doc.write_text("[ok](there.md) [gone](missing.md) [web](https://x.org) [anchor](#top) [part](there.md#top)", encoding="utf-8")
    assert broken_links(doc) == ["missing.md"]
    assert KEY.search("token sk-or-v1-" + "a1b2c3d4e5") and not KEY.search("OPENROUTER_API_KEY=proxy-injected")
