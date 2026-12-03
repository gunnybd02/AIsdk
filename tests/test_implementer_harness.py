"""The experiment harness of tests/experiments/implementer.py, checked offline so the numbers a live run reports can be trusted: what
the copy holds and hides, that the writing tools cannot leave it, that grading counts right, and one whole scripted attempt."""
import sys
from pathlib import Path

import pytest

from aisdk.contract.errors import ToolError
from aisdk.testkit import FakeModel, text_response, tool_call_response

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests" / "experiments"))
import implementer as im  # noqa: E402


def run(coro):
    import asyncio
    return asyncio.run(coro)


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    base = tmp_path_factory.mktemp("work")
    im.prepare(base)
    return base


def test_the_copy_has_what_a_developer_needs_and_hides_the_acceptance_tests_and_the_experiment(pair):
    root = pair / "changed"
    for needed in ("src/aisdk/core/loop.py", "tests/test_loop.py", "tests/live/conftest.py", "examples/hello.py",
                   "docs/adr/0001-kien-truc.md", "docs/specs/max-tokens.md", "pyproject.toml", "README.md"):
        assert (root / needed).is_file(), needed
    for hidden in ("tests/experiments", "docs/experiments", "tests/test_implementer_harness.py", "tests/test_experiment_report.py",
                   ".git", ".harness-export"):
        assert not (root / hidden).exists(), hidden
    assert not list(root.rglob("__pycache__")) and not list(root.rglob("*.pyc"))
    assert im.tree_hash(pair / "pristine") == im.tree_hash(root), "two identical copies"


def tools(root):
    return {t.spec.name: t for t in im.sandbox_tools(root)}


def test_the_writing_tools_work_inside_the_copy_and_never_outside(tmp_path):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "a.py").write_text("x = 1\ny = 1\n", encoding="utf-8")
    t = tools(root)
    assert run(t["write_file"].call({"path": "pkg/new.py", "content": "a\nb\n"})) == "wrote 2 lines to pkg/new.py"
    assert (root / "pkg" / "new.py").read_text(encoding="utf-8") == "a\nb\n"
    assert run(t["edit_file"].call({"path": "a.py", "old_string": "x = 1", "new_string": "x = 2"})) == "edited a.py"
    with pytest.raises(ToolError, match="appears 2 times"):
        run(t["edit_file"].call({"path": "a.py", "old_string": "= ", "new_string": "="}))
    with pytest.raises(ToolError, match="appears 0 times"):
        run(t["edit_file"].call({"path": "a.py", "old_string": "zebra", "new_string": "x"}))
    for bad in ("../outside.py", "/etc/passwd", "pkg/../../x.py", "", ".git/config"):
        with pytest.raises(ToolError, match="outside the repository|empty|.git"):
            run(t["write_file"].call({"path": bad, "content": "x"}))
    assert not (tmp_path / "outside.py").exists() and not (tmp_path / "x.py").exists()


def test_run_tests_runs_pytest_in_the_copy_and_refuses_targets_outside_tests(pair):
    t = tools(pair / "changed")
    out = run(t["run_tests"].call({"target": "tests/test_loop.py"}))
    assert "12 passed" in out.splitlines()[-1]
    for bad in ("src/aisdk/core/loop.py", "../x", "/etc"):
        with pytest.raises(ToolError):
            run(t["run_tests"].call({"target": bad}))


def test_a_test_run_inside_the_copy_never_calls_a_real_model(pair, monkeypatch):
    monkeypatch.setenv("AISDK_LIVE", "1")
    out = run(tools(pair / "changed")["run_tests"].call({"target": "tests/live/test_openrouter_live.py"}))
    assert "skipped" in out.splitlines()[-1] and "passed" not in out.splitlines()[-1]


@pytest.mark.parametrize("output, expected", [
    ("..F\n1 failed, 2 passed in 0.1s", {"passed": 2, "failed": 1, "errors": 0}),
    ("E\n1 error in 0.2s", {"passed": 0, "failed": 0, "errors": 1}),
    ("17 passed, 3 skipped in 1s", {"passed": 17, "failed": 0, "errors": 0}),
    ("2 failed, 5 passed, 2 errors in 3s", {"passed": 5, "failed": 2, "errors": 2}),
    ("no tests ran in 0.01s", {"passed": 0, "failed": 0, "errors": 0}),
])
def test_the_pytest_summary_is_read_right(output, expected):
    assert im.counts(output) == expected


def test_the_size_of_a_patch_counts_files_and_changed_lines_but_not_headers():
    patch = ("diff -ruN pristine/a.py changed/a.py\n--- pristine/a.py\n+++ changed/a.py\n@@ -1 +1,2 @@\n-x = 1\n+x = 2\n+y = 3\n"
             "diff -ruN pristine/b.py changed/b.py\n--- pristine/b.py\n+++ changed/b.py\n@@ -0,0 +1 @@\n+new\n")
    assert im.patch_size(patch) == (2, 3, 1)


def test_the_acceptance_tests_are_seventeen_and_a_copy_of_the_repository_with_the_fix_passes_them_all(pair):
    # Before the fix an untouched copy passed 2 of 17 (the two that check that nothing else changes): see the baseline in
    # docs/experiments/deepseek-max-tokens.md. Attempt 4 of that experiment is now in the repository, so a copy passes all 17.
    graded, patch = im.grade(pair, suite=False)
    assert graded.acceptance_total == 17 and graded.acceptance_passed == 17 and patch == ""
    assert (graded.files_changed, graded.lines_added, graded.lines_removed) == (0, 0, 0)
    assert not (pair / "changed" / "tests" / "_acceptance_check.py").exists(), "the acceptance file is removed after grading"


def test_one_scripted_attempt_goes_through_every_part_and_leaves_the_real_repository_alone(tmp_path):
    script = [
        tool_call_response(("code__grep", {"pattern": "def step", "path": "src/aisdk/core"})),
        tool_call_response(("write_file", {"path": "tests/test_hello.py", "content": "def test_ok():\n    assert True\n"})),
        tool_call_response(("run_tests", {"target": "tests/test_hello.py"})),
        text_response("done: added a test")]
    model = FakeModel(script)
    result, patch = im.attempt(1, "sail", tmp_path, model="fake/x", providers=[model], suite=False)
    assert result.stop == "completed" and result.model_calls == 4 and result.tool_calls == 3 and result.tool_errors == 0
    assert result.tools_used == {"code__grep": 1, "run_tests": 1, "write_file": 1}
    assert (result.files_changed, result.lines_added, result.lines_removed) == (1, 2, 0)
    assert "+def test_ok():" in patch and result.acceptance_passed == 17 and result.repo_unchanged
    returned = model.requests[3].messages[-1].content[0].content
    assert "1 passed" in returned and "src/aisdk/core/loop.py" in model.requests[1].messages[-1].content[0].content
    task = model.requests[0].messages[0].text
    assert "docs/specs" not in task and "Spec: answers cut at max_tokens" in task, "the spec is given in full"
    assert not (REPO / "tests" / "test_hello.py").exists()
