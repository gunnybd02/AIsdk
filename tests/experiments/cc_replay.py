"""Replay commits of this repository with Claude Code driving DeepSeek, and measure what it costs.

For each commit: a throwaway workspace holds the code as it was **before** the commit and the commit's own tests (which fail
there). Claude Code (the real CLI, ``claude -p``) runs in it with DeepSeek through OpenRouter's Anthropic-style endpoint and is
asked to make the tests pass. Then the run is graded by the tests that already exist: the commit's tests, regressions against
the rest of the suite, whether a test file was touched, which source files it changed compared with the original commit, and
how much it read and searched before its first edit. Every model call of the run is kept (tokens in, cache read, cache write,
out, tools), so cache warmth and the growth of the context are visible call by call.

The cost is the real one: the difference in the OpenRouter key's ``usage`` before and after the run. Claude Code's own
``total_cost_usd`` prices DeepSeek as if it were Claude, so it is kept only to show how far off it is.

Safety: the workspace is outside the repository; Claude Code gets its own empty configuration folder, edits are accepted but the
shell is limited to pytest, ls and read-only git; no web tools; no permission bypass. The child process gets no variable whose
name looks like a secret; the network proxy adds the OpenRouter key, so the token passed is a placeholder.

    python3 tests/experiments/cc_replay.py --check            # each workspace: tests red before, green at the commit
    python3 tests/experiments/cc_replay.py --run [--only C]   # the real runs; writes docs/experiments/cc-replay
    python3 tests/experiments/cc_replay.py --arms none,key,pin  # the cache proxy experiment; writes docs/experiments/cc-proxy
    python3 tests/experiments/cc_replay.py --model openai/gpt-6-luna --host openai/flex --effort low [--hints] --out DIR
                                                               # another model, through the AIsdk gateway (host, effort)
    python3 tests/experiments/cc_replay.py --model deepseek/deepseek-v4.1-flash-1017 --host deepinfra/fp8 --batch --out DIR
                                                               # the task also asks to batch the tool calls it already knows

Arms of the proxy experiment: ``none`` calls OpenRouter directly as before; ``key`` goes through ``cache_proxy`` which adds a
cache key per run; ``pin`` adds the key and pins one host. Every arm records the host of each call (``provider`` in the stream).
"""
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cache_proxy  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "docs" / "experiments" / "cc-replay"
MODEL = "deepseek/deepseek-v4.1-flash-1017"
BASE_URL = "https://openrouter.ai/api"
KEY_URL = "https://openrouter.ai/api/v1/key"
PLACEHOLDER = "proxy-injected"  # the proxy replaces it with the real key; no key is ever in this process
COMMITS = ("e9c3961", "5a72aeb", "5871a97", "8ef5a5c", "5d172f8", "7517b0d", "45424ec", "9ecc934")
RERUN = "5a72aeb"  # run again right after, to compare a cold and a warm cache
PROXY_OUT = REPO / "docs" / "experiments" / "cc-proxy"
ARMS = ("none", "key", "pin")
PIN_HOST = "deepinfra/fp8"
PROXY_BUDGET_USD = 1.5
ENDPOINTS_URL = f"https://openrouter.ai/api/v1/models/{MODEL}/endpoints"
BUDGET_USD = 2.0
MAX_TURNS = 80
TIMEOUT_S = 25 * 60
ALLOWED_TOOLS = ("Read", "Edit", "Write", "Glob", "Grep", "Bash(python3 -m pytest:*)", "Bash(python -m pytest:*)", "Bash(ls:*)",
                 "Bash(git diff:*)", "Bash(git status:*)")
DENIED_TOOLS = ("WebFetch", "WebSearch", "Task", "Skill")  # Skill: its built-in skills made Luna stop to ask for them
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
LOOK_TOOLS = {"Read", "Grep", "Glob", "LS", "Bash"}
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH", re.I)
SECRET_VALUE = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")
PROMPT = (
    "You are working in a Python repository: the package `aisdk` is in src/. The tests in {tests} describe behaviour that is not "
    "implemented yet, so they fail now. Change the code under src/ so that these tests pass and the rest of the test suite keeps "
    "passing. Do not change any file under tests/. Run the tests with `python3 -m pytest -q -p no:cacheprovider`. The commit "
    "that originally did this work was titled: \"{subject}\". When the whole suite passes, stop and say in a few lines what you changed."
)


# ---------------------------------------------------------------- the repository's history


def _vcs(*args: str, cwd: Path = REPO, data: Optional[bytes] = None) -> bytes:
    done = subprocess.run(["git", *args], cwd=cwd, input=data, capture_output=True, check=True)
    return done.stdout


def has_commit(commit: str) -> bool:
    return subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=REPO, capture_output=True).returncode == 0


def changed_files(commit: str) -> list[str]:
    return [f for f in _vcs("diff-tree", "-r", "--no-commit-id", "--name-only", commit).decode().split("\n") if f]


def subject(commit: str) -> str:
    return _vcs("log", "-1", "--format=%s", commit).decode().strip()


def test_files(commit: str) -> list[str]:
    """The test modules the commit added or changed that exist at the commit: what pytest runs and grades. Other files it
    changed under tests/ (data, helpers, a test file it deleted) still reach the workspace through ``changed_files``."""
    return [f for f in changed_files(commit) if f.startswith("tests/") and f.endswith(".py") and Path(f).name.startswith("test_")
            and file_at(commit, f) is not None]


def commit_body(commit: str) -> str:
    """The commit message without its subject line: how the original change was done, in its author's words."""
    return _vcs("log", "-1", "--format=%b", commit).decode().strip()


def source_files(commit: str) -> list[str]:
    return [f for f in changed_files(commit) if f.startswith("src/")]


def export_tree(rev: str, dest: Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(_vcs("archive", "--format=tar", rev))) as tar:
        tar.extractall(dest, filter="data")


def file_at(rev: str, path: str) -> Optional[bytes]:
    done = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=REPO, capture_output=True)
    return done.stdout if done.returncode == 0 else None


def workspace(commit: str, dest: Optional[Path] = None) -> Path:
    """The code before ``commit`` plus the commit's own tests (and any other file it changed outside src/), in a fresh repository
    with one commit, so ``git diff`` shows exactly what the agent changed."""
    dest = Path(dest or tempfile.mkdtemp(prefix=f"ccr-{commit}-"))
    export_tree(f"{commit}^", dest)
    for path in changed_files(commit):
        if path.startswith("src/"):
            continue
        content = file_at(commit, path)
        target = dest / path
        if content is None:
            target.unlink(missing_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
    snapshot(dest, f"before {commit}")
    return dest


def snapshot(dest: Path, message: str) -> None:
    """Make ``dest`` a repository whose one commit holds all of it: the workspace and the oracle's tree are alike, so a test
    that needs a repository runs (or is skipped) in both."""
    _vcs("init", "-q", cwd=dest)
    _vcs("add", "-A", cwd=dest)
    _vcs("-c", "user.name=replay", "-c", "user.email=replay@example.invalid", "commit", "-q", "-m", message, cwd=dest)


# ---------------------------------------------------------------- running the tests


@dataclass
class TestRun:
    outcomes: dict[str, str]  # "tests/test_x.py::test_name" -> passed | failed | skipped
    seconds: float
    collection_errors: list[str] = field(default_factory=list)

    def of(self, files: Iterable[str]) -> dict[str, str]:
        files = tuple(files)
        return {k: v for k, v in self.outcomes.items() if k.split("::")[0] in files}

    @property
    def passed(self) -> int:
        return sum(v == "passed" for v in self.outcomes.values())

    @property
    def failed(self) -> int:
        return sum(v == "failed" for v in self.outcomes.values())


def test_env(root: Path, base: Optional[Mapping[str, str]] = None) -> dict[str, str]:
    env = child_env(base if base is not None else os.environ)
    env.update(PYTHONPATH=str(root / "src"), PYTHONDONTWRITEBYTECODE="1")
    return env


def _testcase_key(case: ET.Element) -> str:
    module, name = case.get("classname", ""), case.get("name", "")
    parts = module.split(".")
    for cut, part in enumerate(parts):  # "tests.test_x.TestClass" -> tests/test_x.py, the rest is the class
        if cut and part.startswith("test") and parts[0] == "tests":
            return f"{'/'.join(parts[:cut + 1])}.py::{'::'.join([*parts[cut + 1:], name])}"
    return f"{module}::{name}"


def parse_junit(xml_text: str) -> tuple[dict[str, str], list[str]]:
    outcomes, errors = {}, []
    for case in ET.fromstring(xml_text).iter("testcase"):
        key = _testcase_key(case)
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "failed"
        elif case.find("skipped") is not None:
            outcome = "skipped"
        else:
            outcome = "passed"
        if not case.get("classname"):  # a module that failed to import is reported as a case with no class
            errors.append(case.get("name", ""))
            continue
        outcomes[key] = outcome
    return outcomes, errors


def run_tests(root: Path, paths: Iterable[str] = (), timeout: int = 900) -> TestRun:
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "junit.xml"
        started = time.monotonic()
        try:
            subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}", *paths],
                           cwd=root, env=test_env(root), capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return TestRun({}, time.monotonic() - started, ["timeout"])
        seconds = time.monotonic() - started
        if not report.exists():
            return TestRun({}, seconds, ["no report"])
        outcomes, errors = parse_junit(report.read_text(encoding="utf-8"))
        return TestRun(outcomes, seconds, errors)


# ---------------------------------------------------------------- running Claude Code


GIT_CONFIG_GROUP = re.compile(r"^GIT_CONFIG_(COUNT|KEY_\d+|VALUE_\d+)$")


def child_env(base: Mapping[str, str], **extra: str) -> dict[str, str]:
    """``base`` without any variable whose name looks like a secret, and without Claude Code's own settings. The version control
    settings taken from the environment (``GIT_CONFIG_COUNT`` with its ``GIT_CONFIG_KEY_n`` and ``GIT_CONFIG_VALUE_n``) leave as a
    group: the keys look like secrets by name, and a count left without its keys breaks every command of the tool."""
    env = {k: v for k, v in base.items()
           if not SECRET_NAME.search(k) and not k.startswith(("CLAUDE", "ANTHROPIC", "AISDK_LIVE", "OPENROUTER"))
           and not GIT_CONFIG_GROUP.match(k)}
    env.update(extra)
    return env


def claude_env(ws: Path, config_dir: Path, base: Optional[Mapping[str, str]] = None, base_url: str = BASE_URL,
               model: str = MODEL) -> dict[str, str]:
    env = child_env(base if base is not None else os.environ)
    if base_url.startswith("http://127.0.0.1"):  # the local proxy is reached directly, not through the network proxy
        for name in ("NO_PROXY", "no_proxy"):
            env[name] = ",".join(x for x in (env.get(name, ""), "127.0.0.1", "localhost") if x)
    env.update(CLAUDE_CONFIG_DIR=str(config_dir), ANTHROPIC_BASE_URL=base_url, ANTHROPIC_AUTH_TOKEN=PLACEHOLDER, ANTHROPIC_API_KEY="",
               PYTHONPATH=str(ws / "src"), PYTHONDONTWRITEBYTECODE="1", DISABLE_AUTOUPDATER="1",
               # Claude Code's helper calls (titles, summaries) default to a Claude model: keep every call on DeepSeek
               ANTHROPIC_SMALL_FAST_MODEL=model, ANTHROPIC_DEFAULT_HAIKU_MODEL=model)
    return env


def claude_command(prompt: str, max_turns: int = MAX_TURNS, model: str = MODEL) -> list[str]:
    return ["claude", "-p", prompt, "--model", model, "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--permission-mode", "acceptEdits", "--allowedTools", ",".join(ALLOWED_TOOLS),
            "--disallowedTools", ",".join(DENIED_TOOLS), "--max-turns", str(max_turns)]


def run_claude(ws: Path, prompt: str, timeout: int = TIMEOUT_S, max_turns: int = MAX_TURNS,
               base_url: str = BASE_URL, model: str = MODEL) -> tuple[list[str], float, str]:
    """Run Claude Code in ``ws``; the stream-json lines, the wall time, and how it ended (exit code or timeout)."""
    config_dir = Path(tempfile.mkdtemp(prefix="ccr-config-"))
    started = time.monotonic()
    try:
        done = subprocess.run(claude_command(prompt, max_turns, model), cwd=ws,
                              env=claude_env(ws, config_dir, base_url=base_url, model=model),
                              capture_output=True,
                              text=True, timeout=timeout)
        lines, ended = done.stdout.splitlines(), f"exit {done.returncode}"
    except subprocess.TimeoutExpired as late:
        out = late.stdout.decode() if isinstance(late.stdout, bytes) else (late.stdout or "")
        lines, ended = out.splitlines(), "timeout"
    finally:
        shutil.rmtree(config_dir, ignore_errors=True)
    return lines, time.monotonic() - started, ended


# ---------------------------------------------------------------- reading the stream


@dataclass
class Turn:
    """One model call."""
    number: int
    input: int  # tokens sent that were not read from or written to the cache
    cache_read: int
    cache_write: int
    output: int
    tools: list[str] = field(default_factory=list)
    cost: Optional[float] = None  # what OpenRouter charged for this call, from the stream
    host: Optional[str] = None  # the host that answered (``provider`` in ``message_start``)
    test_runs: int = 0  # shell calls of this turn that ran pytest

    @property
    def prompt(self) -> int:
        return self.input + self.cache_read + self.cache_write


@dataclass
class Stream:
    turns: list[Turn]
    result: dict
    tool_calls: list[str]  # in order

    @property
    def prompt_tokens(self) -> int:
        return sum(t.prompt for t in self.turns)

    @property
    def cache_read(self) -> int:
        return sum(t.cache_read for t in self.turns)

    @property
    def calls_cost(self) -> Optional[float]:
        costs = [t.cost for t in self.turns if t.cost is not None]
        return sum(costs) if costs else None

    @property
    def hit_rate(self) -> Optional[float]:
        return self.cache_read / self.prompt_tokens if self.prompt_tokens else None

    def cold_turns(self) -> list[int]:
        """Calls after the first whose cache read fell below half of the previous call's prompt: the cache was lost (another
        host, or it expired), so that call paid nearly full price."""
        return [b.number for a, b in zip(self.turns, self.turns[1:]) if b.cache_read < 0.5 * a.prompt]

    def host_changes(self) -> list[int]:
        """Calls answered by another host than the call before them (calls with no known host are skipped)."""
        changes, last = [], None
        for t in self.turns:
            if t.host is None:
                continue
            if last is not None and t.host != last:
                changes.append(t.number)
            last = t.host
        return changes

    def hosts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for t in self.turns:
            if t.host:
                counts[t.host] = counts.get(t.host, 0) + 1
        return counts

    def looks_before_first_edit(self) -> int:
        count = 0
        for name in self.tool_calls:
            if name in EDIT_TOOLS:
                return count
            count += name in LOOK_TOOLS
        return count

    def tool_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for name in self.tool_calls:
            counts[name] = counts.get(name, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def parse_stream(lines: Iterable[str]) -> Stream:
    """Claude Code's stream-json with partial messages. The usage of a model call is in its raw ``message_delta`` stream event
    (the ``assistant`` events carry zeros when the model is not Anthropic's); the call is named by the ``message_start`` before
    it. The tools a call asked for are in the ``assistant`` events of the same message id. A ``result`` event ends the run."""
    turns: dict[str, Turn] = {}
    calls: list[str] = []
    seen_tool_ids: set[str] = set()
    result: dict = {}
    current: Optional[str] = None

    def turn_of(key: str) -> Turn:
        if key not in turns:
            turns[key] = Turn(len(turns) + 1, 0, 0, 0, 0)
        return turns[key]

    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if kind == "result":
            result = event
        elif kind == "stream_event":
            raw = event.get("event") or {}
            if raw.get("type") == "message_start":
                message = raw.get("message") or {}
                current = message.get("id") or f"anon-{len(turns)}"
                turn_of(current).host = message.get("provider") or turn_of(current).host
            elif raw.get("type") == "message_delta" and current is not None:
                usage, turn = raw.get("usage") or {}, turn_of(current)
                turn.input = int(usage.get("input_tokens") or 0)
                turn.cache_read = int(usage.get("cache_read_input_tokens") or 0)
                turn.cache_write = int(usage.get("cache_creation_input_tokens") or 0)
                turn.output = int(usage.get("output_tokens") or 0)
                if usage.get("cost") is not None:
                    turn.cost = float(usage["cost"])
        elif kind == "assistant":
            message = event.get("message") or {}
            turn = turn_of(message.get("id") or current or f"anon-{len(turns)}")
            for block in message.get("content") or []:
                if block.get("type") == "tool_use" and block.get("id") not in seen_tool_ids:
                    seen_tool_ids.add(block.get("id"))
                    turn.tools.append(block.get("name", "?"))
                    calls.append(block.get("name", "?"))
                    command = (block.get("input") or {}).get("command") if block.get("name") == "Bash" else None
                    turn.test_runs += isinstance(command, str) and "pytest" in command
    return Stream(list(turns.values()), result, calls)


# ---------------------------------------------------------------- grading


@dataclass
class Grade:
    commit_tests_passed: int
    commit_tests_total: int  # how many the commit's tests count at the commit itself
    regressions: list[str]  # passed before the run, not after
    tests_touched: list[str]  # files under tests/ the agent changed (restored before grading)
    changed: list[str]  # every file it changed, added or deleted
    expected_src: list[str]
    src_recall: float
    src_precision: float
    suite_passed: int
    suite_failed: int

    @property
    def solved(self) -> bool:
        return self.commit_tests_total > 0 and self.commit_tests_passed == self.commit_tests_total and not self.regressions


def changed_in(ws: Path) -> list[str]:
    _vcs("add", "-A", cwd=ws)
    return [f for f in _vcs("diff", "--cached", "--name-only", "HEAD", cwd=ws).decode().split("\n") if f]


def diff_of(ws: Path) -> str:
    _vcs("add", "-A", cwd=ws)
    return _vcs("diff", "--cached", "HEAD", "--", "src", cwd=ws).decode(errors="replace")


def restore_tests(ws: Path) -> list[str]:
    """Put every file under tests/ back as it was given; return the ones the agent had changed."""
    touched = [f for f in changed_in(ws) if f.startswith("tests/")]
    for path in touched:
        _vcs("rm", "-q", "--cached", "--ignore-unmatch", path, cwd=ws)
        original = subprocess.run(["git", "show", f"HEAD:{path}"], cwd=ws, capture_output=True)
        target = ws / path
        if original.returncode == 0:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(original.stdout)
        else:
            target.unlink(missing_ok=True)
    _vcs("add", "-A", cwd=ws)
    return touched


def grade(ws: Path, *, commit_tests: Iterable[str], expected_src: Iterable[str], expected_total: int, before: TestRun) -> Grade:
    touched = restore_tests(ws)
    changed = changed_in(ws)
    after = run_tests(ws)
    mine = after.of(commit_tests)
    regressions = sorted(k for k, v in before.outcomes.items() if v == "passed" and after.outcomes.get(k) != "passed")
    expected = sorted(set(expected_src))
    got = {f for f in changed if f.startswith("src/")}
    hit = len(got & set(expected))
    return Grade(
        commit_tests_passed=sum(v == "passed" for v in mine.values()), commit_tests_total=expected_total, regressions=regressions,
        tests_touched=touched, changed=changed, expected_src=expected, src_recall=hit / len(expected) if expected else 1.0,
        src_precision=hit / len(got) if got else 0.0, suite_passed=after.passed, suite_failed=after.failed + len(after.collection_errors),
    )


# ---------------------------------------------------------------- the real cost


def parse_key_usage(text: str) -> float:
    return float(json.loads(text)["data"]["usage"])


def key_usage() -> float:
    done = subprocess.run(["curl", "-s", "-m", "30", KEY_URL, "-H", f"Authorization: Bearer {PLACEHOLDER}"], capture_output=True,
                          text=True, timeout=60)
    return parse_key_usage(done.stdout)


def settled_usage(wait: float = 6.0, tries: int = 12) -> float:
    """The key's usage once two reads in a row agree (OpenRouter adds a call's cost a few seconds after it ends)."""
    last = key_usage()
    for _ in range(tries):
        time.sleep(wait)
        now = key_usage()
        if abs(now - last) < 1e-12:
            return now
        last = now
    return last


# ---------------------------------------------------------------- the experiment


@dataclass
class Result:
    label: str
    commit: str
    subject: str
    source_lines: int  # lines added plus removed under src/ by the original commit
    ended: str
    subtype: str
    seconds: float
    turns: int
    cost_usd: float  # real, from the key
    calls_cost_usd: Optional[float]  # the sum of the costs OpenRouter put on each call of the stream (a cross-check)
    claude_code_cost_usd: Optional[float]  # what Claude Code reports, priced as Claude
    prompt_tokens: int
    cache_read_tokens: int
    output_tokens: int
    hit_rate: Optional[float]
    cold_turns: list[int]
    looks_before_first_edit: int
    tool_counts: dict[str, int]
    per_turn: list[dict]
    baseline_commit_tests_passed: int
    grade: dict
    solved: bool
    final_text: str
    arm: Optional[str] = None  # proxy experiment: none, key or pin
    hosts: dict = field(default_factory=dict)  # host -> calls it answered
    host_changes: list = field(default_factory=list)  # calls answered by another host than the call before
    first_turn_cache_read: int = 0
    proxy_calls: list = field(default_factory=list)  # what the proxy recorded (arms key and pin)
    system_hash: Optional[str] = None  # of the first call's system prompt, seen by the proxy
    system_change: Optional[dict] = None  # where the first system prompt differs from the previous run's of the same arm
    model: Optional[str] = None  # another model than the default, run through the gateway
    effort: Optional[str] = None  # the reasoning effort the gateway's route added
    hints: bool = False  # the task named the source files to change
    batch: bool = False  # the task asked to batch the tool calls the model already knows
    how: bool = False  # the task gave the original commit's message body
    batching: dict = field(default_factory=dict)  # batch_stats of the run
    gateway_errors: list = field(default_factory=list)  # calls the upstream refused: status and its reason


def source_lines(commit: str) -> int:
    total = 0
    for row in _vcs("show", "--numstat", "--format=", commit).decode().splitlines():
        added, removed, path = row.split("\t")
        if path.startswith("src/") and added != "-":
            total += int(added) + int(removed)
    return total


def oracle(commit: str) -> int:
    """How many tests the commit's test files hold at the commit itself, all of which must pass there."""
    with tempfile.TemporaryDirectory(prefix="ccr-oracle-") as tmp:
        root = Path(tmp)
        export_tree(commit, root)
        snapshot(root, f"at {commit}")
        run = run_tests(root, test_files(commit))
        mine = run.of(test_files(commit))
        if not any(v == "passed" for v in mine.values()) or any(v not in ("passed", "skipped") for v in mine.values()):
            raise AssertionError(f"{commit}: its own tests do not all pass at the commit: {run.collection_errors}")
        return sum(v == "passed" for v in mine.values())  # a skipped test (a live one, say) counts neither way


def check(commits: Iterable[str]) -> dict[str, dict]:
    report = {}
    for commit in commits:
        total = oracle(commit)
        ws = workspace(commit)
        try:
            before = run_tests(ws).of(test_files(commit))
            report[commit] = {"tests": total, "passing_before": sum(v == "passed" for v in before.values())}
        finally:
            shutil.rmtree(ws, ignore_errors=True)
        print(commit, report[commit], flush=True)
    return report


def system_change(before: str, now: str, context: int = 60) -> Optional[dict]:
    """Where two system prompts first differ, with a little text around it from each (None when they are the same)."""
    if before == now:
        return None
    offset = next((i for i, (a, b) in enumerate(zip(before, now)) if a != b), min(len(before), len(now)))
    lo = max(0, offset - context)
    return {"offset": offset, "chars": len(now), "share_same": round(offset / max(len(now), 1), 4),
            "before": scrub(before[lo:offset + context]), "after": scrub(now[lo:offset + context])}


HINTS = "\n\nThe original change edited these files: {files}."
HOW = "\n\nHow the original change did it, in its author's words:\n{body}"
BATCH = ("\n\nWhen you already know several edits or several files to read, make them in one reply, as several tool "
         "calls at once, instead of one per reply.")


def task_prompt(commit: str, hints: bool = False, batch: bool = False, how: bool = False) -> str:
    """The task for a commit; with ``hints``, it also names the source files the original change edited (more hand-holding);
    with ``how``, it also gives the original commit's message body (the most hand-holding); with ``batch``, it asks to make the
    tool calls the model already knows in one reply."""
    prompt = PROMPT.format(tests=", ".join(test_files(commit)), subject=subject(commit))
    return (prompt + (HINTS.format(files=", ".join(source_files(commit))) if hints else "")
            + (HOW.format(body=commit_body(commit)) if how else "") + (BATCH if batch else ""))


def batch_stats(per_turn: list[dict]) -> dict:
    """How a run batched its tool calls: calls per turn that called a tool, the share of turns that edit and edit more than
    once, the share of turns that call several tools, the test runs, and the context of the last call."""
    acting = [t for t in per_turn if t["tools"]]
    editing = [t for t in acting if any(name in EDIT_TOOLS for name in t["tools"])]
    edits = sum(name in EDIT_TOOLS for t in per_turn for name in t["tools"])
    return {
        "tool_calls": sum(len(t["tools"]) for t in per_turn),
        "tool_turns": len(acting),
        "calls_per_tool_turn": round(sum(len(t["tools"]) for t in acting) / len(acting), 3) if acting else None,
        "multi_call_turns": sum(len(t["tools"]) > 1 for t in acting),
        "edits": edits,
        "edit_turns": len(editing),
        "multi_edit_turns": sum(sum(name in EDIT_TOOLS for name in t["tools"]) > 1 for t in editing),
        "test_runs": sum(t.get("test_runs", 0) for t in per_turn),
        "last_prompt": per_turn[-1]["prompt"] if per_turn else 0,
    }


def gateway_for(model: str, host: str, effort: Optional[str], ledger: Path, cache: Optional[dict] = None):
    """The AIsdk gateway of one run: the model pinned to ``host``, with ``effort`` as its reasoning effort, and the gateway's
    ``cache`` options when given."""
    from aisdk.config_loader import gateway_config_from_dict
    from aisdk.gateway import Gateway

    route = {"match": model, "hosts": [host], **({"body": {"reasoning": {"effort": effort}}} if effort else {})}
    config = {"listen": "127.0.0.1:0", "ledger": str(ledger), "routes": [route], **({"cache": cache} if cache else {})}
    return Gateway(gateway_config_from_dict(config), environ={})


def replay(commit: str, label: str, arm: Optional[str] = None, key_label: Optional[str] = None,
           previous_system: Optional[str] = None, model: str = MODEL, effort: Optional[str] = None, hints: bool = False,
           host: Optional[str] = None, batch: bool = False, how: bool = False) -> tuple[Result, str, str]:
    """One run. Without ``arm`` it is the first experiment (cost from the key as well). With ``arm`` it runs through the proxy
    for ``key`` and ``pin``, and returns the first system prompt the proxy saw, to compare with the next run of the arm."""
    total = oracle(commit)
    ws = workspace(commit)
    proxy: Optional[cache_proxy.Proxy] = None
    gateway, ledger_dir = None, None
    try:
        before = run_tests(ws)
        tests = test_files(commit)
        prompt = task_prompt(commit, hints, batch, how)
        base_url = BASE_URL
        if host is not None:
            ledger_dir = Path(tempfile.mkdtemp(prefix="ccr-ledger-"))
            gateway = gateway_for(model, host, effort, ledger_dir / "ledger.jsonl").start()
            base_url = gateway.base_url
        if arm in ("key", "pin"):
            proxy = cache_proxy.Proxy(arm, key=f"ccr-{key_label or label}-{arm}", pin=PIN_HOST if arm == "pin" else None).start()
            base_url = proxy.base_url
        spent_before = settled_usage() if arm is None else 0.0
        lines, seconds, ended = run_claude(ws, prompt, base_url=base_url, model=model)
        spent_after = settled_usage() if arm is None else 0.0
        stream = parse_stream(lines)
        records = proxy.records() if proxy else []
        refused = []
        if gateway is not None:
            from aisdk.core.gateway import read_ledger
            path = ledger_dir / "ledger.jsonl"
            calls = read_ledger(path.read_text().splitlines()) if path.exists() else []
            refused = [f"{c.status}: {c.error or '?'} [{', '.join(c.sent_keys)}]" for c in calls if c.status >= 400]
        first_system = proxy.first_system if proxy else ""
        patch = diff_of(ws)
        graded = grade(ws, commit_tests=tests, expected_src=source_files(commit), expected_total=total, before=before)
        result = Result(
            label=label, commit=commit, subject=subject(commit), source_lines=source_lines(commit), ended=ended,
            subtype=str(stream.result.get("subtype", "none")), seconds=round(seconds, 1), turns=len(stream.turns),
            cost_usd=round(spent_after - spent_before, 9), claude_code_cost_usd=stream.result.get("total_cost_usd"),
            calls_cost_usd=None if stream.calls_cost is None else round(stream.calls_cost, 9),
            prompt_tokens=stream.prompt_tokens, cache_read_tokens=stream.cache_read,
            output_tokens=sum(t.output for t in stream.turns), hit_rate=None if stream.hit_rate is None else round(stream.hit_rate, 4),
            cold_turns=stream.cold_turns(), looks_before_first_edit=stream.looks_before_first_edit(), tool_counts=stream.tool_counts(),
            per_turn=(per_turn := [{**asdict(t), "prompt": t.prompt} for t in stream.turns]),
            baseline_commit_tests_passed=sum(v == "passed" for v in before.of(tests).values()), grade=asdict(graded),
            solved=graded.solved, final_text=str(stream.result.get("result", ""))[:2000],
            arm=arm, hosts=stream.hosts(), host_changes=stream.host_changes(),
            first_turn_cache_read=stream.turns[0].cache_read if stream.turns else 0, proxy_calls=records,
            system_hash=records[0]["system_hash"] if records else None,
            system_change=system_change(previous_system, first_system) if previous_system and first_system else None,
            model=model if model != MODEL else None, effort=effort, hints=hints, gateway_errors=[scrub(e)[:600] for e in refused],
            batch=batch, batching=batch_stats(per_turn), how=how,
        )
        return result, patch, first_system
    finally:
        if proxy:
            proxy.close()
        if gateway is not None:
            gateway.close()
        if ledger_dir is not None:
            shutil.rmtree(ledger_dir, ignore_errors=True)
        shutil.rmtree(ws, ignore_errors=True)


def scrub(text: str) -> str:
    return SECRET_VALUE.sub("[redacted]", text)


def save(results: list[Result], out: Path = OUT, extra: Optional[dict] = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    data = {"model": MODEL, "harness": "Claude Code (claude -p)", "budget_usd": BUDGET_USD, "max_turns": MAX_TURNS,
            "timeout_s": TIMEOUT_S, "total_cost_usd": round(sum(r.cost_usd for r in results), 9), **(extra or {}),
            "runs": [asdict(r) for r in results]}
    (out / "results.json").write_text(scrub(json.dumps(data, indent=1, ensure_ascii=False)) + "\n", encoding="utf-8")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="only check the workspaces")
    parser.add_argument("--run", action="store_true", help="run Claude Code on every commit")
    parser.add_argument("--only", nargs="*", help="commits to run (default: all, then the rerun)")
    parser.add_argument("--arms", help="the cache proxy experiment: arms to run for each commit, such as none,key,pin")
    parser.add_argument("--model", help="another model (an OpenRouter id), run through the gateway pinned to --host")
    parser.add_argument("--host", help="the OpenRouter host to pin the model to, such as openai/flex")
    parser.add_argument("--effort", help="the reasoning effort the gateway adds: minimal, low, medium or high")
    parser.add_argument("--hints", action="store_true", help="name the source files to change in the task")
    parser.add_argument("--batch", action="store_true", help="ask the model to batch the tool calls it already knows")
    parser.add_argument("--how", action="store_true", help="give the original commit's message body in the task")
    parser.add_argument("--out", help="the folder for this variant's results.json")
    parser.add_argument("--budget", type=float, default=0.7, help="stop the variant once its calls cost this much")
    args = parser.parse_args(argv)
    if args.check:
        check(COMMITS)
        return 0
    if args.arms:
        return run_arms(args.arms.split(","), args.only)
    if args.model or args.out:
        if not (args.model and args.host and args.out):
            parser.error("a variant needs --model, --host and --out")
        return run_variant(args.model, args.host, args.effort, args.hints, Path(args.out), args.only, args.budget, args.batch,
                           args.how)
    if not args.run:
        parser.print_help()
        return 2
    plan = [(c, c) for c in (args.only or COMMITS)] + ([] if args.only else [(RERUN, f"{RERUN}-run2")])
    results: list[Result] = []
    for commit, label in plan:
        spent = sum(r.cost_usd for r in results)
        if spent >= BUDGET_USD:
            print(f"budget reached (${spent:.4f}); stopping before {label}", flush=True)
            break
        result, patch, _ = replay(commit, label)
        results.append(result)
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{label}.patch").write_text(scrub(patch), encoding="utf-8")
        save(results)
        print(f"{label}: solved={result.solved} {result.grade['commit_tests_passed']}/{result.grade['commit_tests_total']} "
              f"regressions={len(result.grade['regressions'])} turns={result.turns} {result.seconds}s ${result.cost_usd:.5f} "
              f"(calls ${result.calls_cost_usd}, Claude Code says ${result.claude_code_cost_usd}) hit={result.hit_rate} "
              f"cold={result.cold_turns} ended={result.ended}",
              flush=True)
    return 0


def endpoint_prices() -> dict[str, dict]:
    """The hosts of the model and their prices per token, as OpenRouter lists them now."""
    done = subprocess.run(["curl", "-s", "-m", "30", ENDPOINTS_URL, "-H", f"Authorization: Bearer {PLACEHOLDER}"], capture_output=True,
                          text=True, timeout=60)
    prices = {}
    for e in json.loads(done.stdout)["data"]["endpoints"]:
        p = e.get("pricing") or {}
        prices[e["tag"]] = {"name": e.get("provider_name"), "prompt": float(p.get("prompt") or 0),
                            "cache_read": float(p.get("input_cache_read") or 0), "completion": float(p.get("completion") or 0)}
    return prices


def arm_plan(arms: Iterable[str], only: Optional[Iterable[str]] = None) -> list[tuple[str, str, str]]:
    """(commit, label, arm), the arms taking turns on each commit so that the time of day weighs on them alike."""
    arms = list(arms)
    if not arms or any(a not in ARMS for a in arms):
        raise ValueError(f"arms are some of {ARMS}")
    runs = [(c, c) for c in (only or COMMITS)] + ([] if only else [(RERUN, f"{RERUN}-run2")])
    return [(commit, label, arm) for commit, label in runs for arm in arms]


def variant_label(commit: str, effort: Optional[str], hints: bool, batch: bool = False, how: bool = False) -> str:
    return f"{commit}:{effort or 'default'}{'+hints' if hints else ''}{'+how' if how else ''}{'+batch' if batch else ''}"


def run_variant(model: str, host: str, effort: Optional[str], hints: bool, out: Path, only: Optional[list[str]] = None,
                budget: float = 0.7, batch: bool = False, how: bool = False) -> int:
    """One model, host, effort and level of hints on the eight commits; the cost is what the stream says each call cost."""
    extra = {"experiment": "model variant", "model": model, "host": host, "effort": effort, "hints": hints, "batch": batch,
             "how": how, "budget_usd": budget}
    results: list[Result] = []
    for commit in (only or COMMITS):
        spent = sum(r.calls_cost_usd or 0 for r in results)
        if spent >= budget:
            print(f"budget reached (${spent:.4f}); stopping before {commit}", flush=True)
            break
        result, _, _ = replay(commit, variant_label(commit, effort, hints, batch, how), model=model, effort=effort, hints=hints,
                              host=host, batch=batch, how=how)
        results.append(result)
        save(results, out, extra)
        print(f"{result.label}: solved={result.solved} {result.grade['commit_tests_passed']}/{result.grade['commit_tests_total']} "
              f"turns={result.turns} {result.seconds}s calls ${result.calls_cost_usd} hit={result.hit_rate} "
              f"refused={len(result.gateway_errors)} ended={result.ended}", flush=True)
    return 0


def run_arms(arms: list[str], only: Optional[list[str]] = None) -> int:
    plan = arm_plan(arms, only)
    extra = {"experiment": "cache proxy", "arms": arms, "pin_host": PIN_HOST, "budget_usd": PROXY_BUDGET_USD,
             "prices": endpoint_prices(), "key_usage_before": settled_usage()}
    results: list[Result] = []
    last_system: dict[str, str] = {}
    for commit, label, arm in plan:
        spent = sum(r.calls_cost_usd or 0 for r in results)
        if spent >= PROXY_BUDGET_USD:
            print(f"budget reached (${spent:.4f}); stopping before {label} {arm}", flush=True)
            break
        result, _, first_system = replay(commit, f"{label}:{arm}", arm=arm, key_label=label, previous_system=last_system.get(arm))
        if first_system:
            last_system[arm] = first_system
        results.append(result)
        save(results, PROXY_OUT, extra)
        print(f"{label} {arm}: solved={result.solved} {result.grade['commit_tests_passed']}/{result.grade['commit_tests_total']} "
              f"turns={result.turns} {result.seconds}s calls ${result.calls_cost_usd} hit={result.hit_rate} cold={result.cold_turns} "
              f"hosts={result.hosts} changes={result.host_changes} first_read={result.first_turn_cache_read} ended={result.ended}",
              flush=True)
    extra["key_usage_after"] = settled_usage()
    save(results, PROXY_OUT, extra)
    return 0


if __name__ == "__main__":
    sys.exit(main())
