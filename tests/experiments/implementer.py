"""An experiment: give a code change to a model running inside AIsdk, in a copy of this repository, and measure how well it does.

    AISDK_LIVE=1 python tests/experiments/implementer.py --attempts 3 --host sail --out docs/experiments

For each attempt:
1. Copy the repository to a fresh temporary folder (no .git, no experiments: the implementer never sees the acceptance tests; the live
   tests are there but stay skipped, since AISDK_LIVE is removed from the environment of every test run), and keep a second,
   untouched copy to diff against.
2. Run an AIsdk agent on DeepSeek with: the read-only code tools server (grep, glob, read, ls, outline, bash) rooted at the copy,
   ``write_file`` and ``edit_file`` locked in the copy, and ``run_tests``. The task is the spec ``docs/specs/max-tokens.md``.
3. Grade the copy: the acceptance tests (``truncation_acceptance.py``, never shown), the whole old suite, the size of the diff, and
   the cost and steps of the run.

The real repository is hashed before and after: nothing the implementer does can reach it.
"""
import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

REPO = Path(__file__).resolve().parents[2]
ACCEPTANCE = Path(__file__).with_name("truncation_acceptance.py")
SPEC = REPO / "docs" / "specs" / "max-tokens.md"
CODE_SERVER = REPO / "tests" / "servers" / "codetools_server.py"
MODEL = "openrouter/deepseek/deepseek-v4.1-flash-1017"
HOSTS = {"sail": "sail-research/fp4/us", "deepinfra": "deepinfra/fp8"}
SKIPPED = {".git", ".harness-export", "__pycache__", ".pytest_cache", ".venv", "node_modules"}
MAX_USD = 0.30

sys.path.insert(0, str(REPO / "tests" / "live"))
from costreport import summarize  # noqa: E402

from aisdk.config_loader import config_from_dict, open_agent  # noqa: E402
from aisdk.contract.errors import ToolError  # noqa: E402
from aisdk.core.tools import FunctionTool, function_tool  # noqa: E402

SYSTEM = ("You are a senior Python engineer working in a repository. All paths are relative to its root. Read the code before you "
          "change it. Change only what the task needs, keep the existing style, never change existing tests unless the task says so, "
          "and run the tests. You are done only when run_tests reports that the whole suite passes.")
TASK = ("Implement the change described in this spec. Put new tests in tests/test_truncation.py. Run run_tests (with no target, the "
        "whole suite) until everything passes, then reply with a short summary of what you changed.\n\n")


# --- the copy -----------------------------------------------------------------------------------------------------------
HIDDEN = {("tests", "experiments"), ("docs", "experiments"), ("tests", "test_implementer_harness.py"),
          ("tests", "test_experiment_report.py")}


def _ignore(directory: str, names: list[str]) -> set[str]:
    here = Path(directory).name
    skipped = {n for n in names if n in SKIPPED or n.endswith(".pyc") or n.startswith(".tmp")}
    return skipped | {n for n in names if (here, n) in HIDDEN}


def make_sandbox(base: Path) -> Path:
    """A copy of the repository as a developer would have it, minus what the implementer must not see: the acceptance tests and the
    experiment itself, version control and caches."""
    root = base / "repo"
    shutil.copytree(REPO, root, ignore=_ignore)
    return root


def tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file() and not (set(path.relative_to(root).parts) & SKIPPED) and not path.name.endswith(".pyc"):
            digest.update(path.relative_to(root).as_posix().encode() + path.read_bytes())
    return digest.hexdigest()


# --- the tools that change the copy -----------------------------------------------------------------------------------
def _inside(root: Path, path: str) -> Path:
    if not isinstance(path, str) or not path.strip() or "\x00" in path:
        raise ToolError("the path is empty or not valid")
    target = (root / path.strip()).resolve()
    if target != root and root not in target.parents:
        raise ToolError(f"the path {path!r} is outside the repository")
    if ".git" in target.relative_to(root).parts:
        raise ToolError("the .git folder may not be touched")
    return target


def _pytest(root: Path, args: Sequence[str], timeout: int = 600) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "AISDK_LIVE"}  # never let a test run inside the copy call a real model
    env.update(PYTHONPATH=str(root / "src"), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args], cwd=root, env=env,
                          capture_output=True, text=True, timeout=timeout)


def sandbox_tools(root: Path) -> list[FunctionTool]:
    root = root.resolve()

    @function_tool
    def write_file(path: str, content: str) -> str:
        """Create or replace a whole file. Use it for new files; prefer edit_file to change an existing one."""
        target = _inside(root, path)
        if target.is_dir():
            raise ToolError(f"{path} is a directory")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"wrote {len(content.splitlines())} lines to {path}"

    @function_tool
    def edit_file(path: str, old_string: str, new_string: str) -> str:
        """Replace one exact piece of text in a file. old_string must appear exactly once: include enough lines around it."""
        target = _inside(root, path)
        if not target.is_file():
            raise ToolError(f"no such file: {path}")
        text = target.read_text(encoding="utf-8")
        count = text.count(old_string) if old_string else 0
        if count != 1:
            raise ToolError(f"old_string appears {count} times in {path}; it must appear exactly once")
        target.write_text(text.replace(old_string, new_string, 1), encoding="utf-8")
        return f"edited {path}"

    @function_tool
    def run_tests(target: str = "") -> str:
        """Run the tests with pytest and give the end of the output. No target: the whole suite. A target: a test file or folder."""
        args = ["-q", "--tb=short"]
        if target.strip():
            path = _inside(root, target.split("::")[0])
            if "tests" not in path.relative_to(root).parts:
                raise ToolError("the target must be under tests/")
            args.append(target.strip())
        try:
            done = _pytest(root, args)
        except subprocess.TimeoutExpired:
            return "the tests did not finish within 600 seconds"
        lines = (done.stdout + done.stderr).strip().splitlines()
        return "\n".join(lines[-80:])

    return [write_file, edit_file, run_tests]


# --- grading ------------------------------------------------------------------------------------------------------------
def counts(output: str) -> dict[str, int]:
    """passed, failed and errors from the last summary line of pytest."""
    summary = next((line for line in reversed(output.strip().splitlines()) if re.search(r"\d+ (passed|failed|error)", line)), "")
    found = {kind: int(n) for n, kind in re.findall(r"(\d+) (passed|failed|errors?)", summary)}
    return {"passed": found.get("passed", 0), "failed": found.get("failed", 0),
            "errors": found.get("error", 0) + found.get("errors", 0)}


def acceptance_total() -> int:
    return len(re.findall(r"^def test_", ACCEPTANCE.read_text(encoding="utf-8"), re.M))


def diff(pristine: Path, changed: Path) -> str:
    done = subprocess.run(["diff", "-ruN", "-x", "__pycache__", "-x", "*.pyc", "-x", ".pytest_cache", pristine.name, changed.name],
                          cwd=pristine.parent, capture_output=True, text=True)
    return done.stdout


def patch_size(patch: str) -> tuple[int, int, int]:
    files = len(re.findall(r"^diff -ruN ", patch, re.M))
    added = sum(1 for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in patch.splitlines() if line.startswith("-") and not line.startswith("---"))
    return files, added, removed


@dataclass
class Grade:
    acceptance_passed: int
    acceptance_total: int
    suite_passed: int
    suite_failed: int
    suite_errors: int
    files_changed: int
    lines_added: int
    lines_removed: int


def grade(work: Path, suite: bool = True) -> tuple[Grade, str]:
    """Grade a work folder that holds ``pristine`` and ``changed``. Returns the grade and the patch."""
    pristine, changed = work / "pristine", work / "changed"
    patch = diff(pristine, changed)
    check = changed / "tests" / "_acceptance_check.py"
    shutil.copy2(ACCEPTANCE, check)
    try:
        accepted = counts(_pytest(changed, ["-q", "--tb=no", str(check.relative_to(changed))]).stdout)
    finally:
        check.unlink()
    whole = counts(_pytest(changed, ["-q", "--tb=no", "tests"]).stdout) if suite else {"passed": 0, "failed": 0, "errors": 0}
    files, added, removed = patch_size(patch)
    return Grade(accepted["passed"], acceptance_total(), whole["passed"], whole["failed"], whole["errors"], files, added, removed), patch


def prepare(base: Path) -> Path:
    """``base/pristine`` and ``base/changed``: two identical copies of the repository."""
    root = make_sandbox(base / "tmp")
    shutil.move(str(root), str(base / "pristine"))
    shutil.copytree(base / "pristine", base / "changed")
    shutil.rmtree(base / "tmp")
    return base / "changed"


# --- one attempt --------------------------------------------------------------------------------------------------------
@dataclass
class Result:
    attempt: int
    host: str
    stop: str
    model_calls: int
    tool_calls: int
    tool_errors: int
    input_tokens: int
    output_tokens: int
    cache_hit: float
    cost_usd: Optional[float]
    seconds: float
    acceptance_passed: int
    acceptance_total: int
    suite_passed: int
    suite_failed: int
    suite_errors: int
    files_changed: int
    lines_added: int
    lines_removed: int
    repo_unchanged: bool
    tools_used: dict
    summary: str
    stop_reasons: dict = None  # how many answers ended each way (end_turn, tool_use, max_tokens...): a cut answer shows here
    last_stop_reason: str = ""  # why the last answer ended; "max_tokens" means it was cut


def agent_config(root: Path, host: str, model: str = MODEL, max_steps: int = 60) -> Any:
    real = model.startswith("openrouter/")
    options = {"openrouter": {"only": [HOSTS[host]], "allow_fallbacks": False}} if real else {}
    budget = {"max_steps": max_steps, **({"max_usd": MAX_USD} if real else {})}  # a fake model reports no cost: no money cap
    return config_from_dict({
        "model": model, "system": SYSTEM, "max_tokens": 8000, "budget": budget,
        "provider_options": options,
        "mcp": [{"name": "code", "command": [sys.executable, "-I", str(CODE_SERVER), str(root)], "timeout_s": 60}],
    })


def attempt(number: int, host: str, base: Path, *, model: str = MODEL, providers: Sequence[Any] = (), max_steps: int = 60,
            suite: bool = True) -> tuple[Result, str]:
    """Run one attempt in ``base`` (an empty folder) and grade it. Returns the result and the patch."""
    before = tree_hash(REPO)
    changed = prepare(base)
    task = TASK + SPEC.read_text(encoding="utf-8")

    async def go():
        async with open_agent(agent_config(changed, host, model, max_steps), providers=list(providers),
                              tools=sandbox_tools(changed)) as agent:
            return await agent.run(task)

    run = asyncio.run(go())
    report = summarize(run, changed)
    graded, patch = grade(base, suite=suite)
    result = Result(
        attempt=number, host=host, stop=run.stop, model_calls=len(report.steps), tool_calls=report.tool_calls,
        tool_errors=report.tool_errors, input_tokens=report.input_tokens, output_tokens=report.output_tokens,
        cache_hit=round(report.cache_hit_rate or 0.0, 3), cost_usd=report.cost_usd, seconds=round(report.seconds, 1),
        acceptance_passed=graded.acceptance_passed, acceptance_total=graded.acceptance_total, suite_passed=graded.suite_passed,
        suite_failed=graded.suite_failed, suite_errors=graded.suite_errors, files_changed=graded.files_changed,
        lines_added=graded.lines_added, lines_removed=graded.lines_removed, repo_unchanged=before == tree_hash(REPO),
        tools_used=dict(sorted(report.tool_counts.items())), summary=run.text.strip()[:400],
        stop_reasons={r: sum(1 for s in report.steps if s.stop_reason == r) for r in sorted({s.stop_reason for s in report.steps})},
        last_stop_reason=report.steps[-1].stop_reason if report.steps else "")
    return result, patch


def baseline() -> Grade:
    """The acceptance and suite results of the untouched repository: what an implementer starts from."""
    with tempfile.TemporaryDirectory() as folder:
        prepare(Path(folder))
        return grade(Path(folder))[0]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--attempts", type=int, default=1)
    parser.add_argument("--first", type=int, default=1, help="number of the first attempt")
    parser.add_argument("--host", choices=sorted(HOSTS), default="sail")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if os.environ.get("AISDK_LIVE") != "1":
        print("set AISDK_LIVE=1: this calls a real model and costs money", file=sys.stderr)
        return 2
    os.environ.setdefault("OPENROUTER_API_KEY", "proxy-injected")
    args.out.mkdir(parents=True, exist_ok=True)
    for number in range(args.first, args.first + args.attempts):
        with tempfile.TemporaryDirectory() as folder:
            result, patch = attempt(number, args.host, Path(folder))
        (args.out / f"attempt-{number}.patch").write_text(patch, encoding="utf-8")
        line = json.dumps(asdict(result), ensure_ascii=False)
        with (args.out / "results.jsonl").open("a", encoding="utf-8") as out:
            out.write(line + "\n")
        print(line, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
