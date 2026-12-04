"""Turn a ``RunResult`` into a cost report: one row per model call (tokens, cache, cost, the tools it asked for, the host that
served it), totals, and how many of the ``path:line`` citations in the answer point at a line that really exists.

The numbers come from the run's own events (``ModelResponded`` carries the usage, and the cost OpenRouter reported), so the
report adds nothing the run did not record.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from aisdk.contract.events import ModelResponded, RunResult, ToolRequested, ToolReturned

_CITATION = re.compile(r"`?([A-Za-z0-9_./-]+\.(?:py|md|toml|json|txt)):(\d+)(?:-(\d+))?`?")


@dataclass(frozen=True)
class Step:
    number: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cost_usd: Optional[float]
    tools: tuple[str, ...]
    host: str
    stop_reason: str = ""  # why the answer ended: end_turn, tool_use, max_tokens or other


@dataclass(frozen=True)
class Citation:
    path: str
    line: int
    valid: bool  # the file exists and has that line, and the line is not blank
    exact: bool = True  # written as a path from the repository root (False: only the file name, which is unique in the repository)


@dataclass
class Report:
    steps: list[Step] = field(default_factory=list)
    tool_counts: dict[str, int] = field(default_factory=dict)
    tool_errors: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: Optional[float] = 0.0
    seconds: float = 0.0
    citations: list[Citation] = field(default_factory=list)
    stop: str = ""
    answer_words: int = 0
    truncated: bool = False  # the last model answer stopped because it hit max_tokens, so the text may end in the middle

    @property
    def tool_calls(self) -> int:
        return sum(self.tool_counts.values())

    @property
    def cache_hit_rate(self) -> Optional[float]:
        return self.cache_read_tokens / self.input_tokens if self.input_tokens else None

    @property
    def citation_accuracy(self) -> Optional[float]:
        return sum(c.valid for c in self.citations) / len(self.citations) if self.citations else None

    def render(self, title: str) -> str:
        rows = [f"== {title} ==", f"{'step':>4} {'in':>7} {'out':>6} {'cached':>7} {'cost $':>9}  {'stop':<10} {'host':<14} tools"]
        for s in self.steps:
            cost = "n/a" if s.cost_usd is None else f"{s.cost_usd:.6f}"
            rows.append(f"{s.number:>4} {s.input_tokens:>7} {s.output_tokens:>6} {s.cache_read_tokens:>7} {cost:>9}  "
                        f"{s.stop_reason:<10} {s.host:<14} {', '.join(s.tools) or '-'}")
        total = "n/a" if self.cost_usd is None else f"{self.cost_usd:.6f}"
        rate = "n/a" if self.cache_hit_rate is None else f"{self.cache_hit_rate:.0%}"
        accuracy = "no citations" if self.citation_accuracy is None else \
            f"{sum(c.valid for c in self.citations)}/{len(self.citations)} point at a real line"
        rows += [f"total: {len(self.steps)} model calls, {self.tool_calls} tool calls ({self.tool_errors} errors), "
                 f"in {self.input_tokens} / out {self.output_tokens} tokens, cache hit {rate}, cost ${total}, {self.seconds:.1f}s, "
                 f"stop={self.stop}{' (ANSWER CUT AT max_tokens)' if self.truncated else ''}",
                 f"tools: {', '.join(f'{n} x{c}' for n, c in sorted(self.tool_counts.items(), key=lambda kv: -kv[1])) or '-'}",
                 f"answer: {self.answer_words} words, citations: {accuracy}"]
        return "\n".join(rows)


def _by_name(repo: Path) -> dict[str, list[Path]]:
    names: dict[str, list[Path]] = {}
    for folder in ("src", "tests", "docs", "examples"):
        for path in (repo / folder).rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                names.setdefault(path.name, []).append(path)
    return names


def citations(text: str, repo: Path) -> list[Citation]:
    """The distinct ``path:line`` pairs of a text. A citation is valid when the file exists in ``repo``, has that line, and the line is
    not blank. A bare file name (``budget.py:3``) counts when exactly one file of the repository has that name; ``exact`` says which."""
    found, seen, names = [], set(), None
    root = repo.resolve()
    for path, line, _ in _CITATION.findall(text):
        key = (path, int(line))
        if key in seen:
            continue
        seen.add(key)
        target, exact = repo / path, True
        if not target.is_file() and "/" not in path:
            names = names if names is not None else _by_name(repo)
            candidates = names.get(path, [])
            if len(candidates) == 1:
                target, exact = candidates[0], False
        try:
            rows = target.read_text(encoding="utf-8", errors="replace").splitlines() if target.is_file() else []
            valid = bool(rows) and root in target.resolve().parents and 1 <= int(line) <= len(rows) and bool(rows[int(line) - 1].strip())
        except OSError:
            valid = False
        found.append(Citation(path, int(line), valid, exact))
    return found


def summarize(result: RunResult, repo: Path) -> Report:
    """Build the report of one run."""
    hosts = [m.extra.get("served_by", "?") for m in result.messages if m.role == "assistant"]
    report = Report(stop=result.stop, answer_words=len(result.text.split()))
    current: Optional[dict] = None
    current_tools: list[str] = []
    last_stop = ""
    for event in result.events:
        if isinstance(event, ModelResponded):
            last_stop = event.stop_reason
            if current:
                report.steps.append(Step(**current, tools=tuple(current_tools)))  # type: ignore[arg-type]
            usage = event.usage
            current_tools = []
            current = dict(number=event.step, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                           cache_read_tokens=usage.cache_read_tokens, cost_usd=usage.cost_usd, stop_reason=event.stop_reason,
                           host=hosts[len(report.steps)] if len(report.steps) < len(hosts) else "?")
        elif isinstance(event, ToolRequested):
            current_tools.append(event.name)  # type: ignore[possibly-undefined]
            report.tool_counts[event.name] = report.tool_counts.get(event.name, 0) + 1
        elif isinstance(event, ToolReturned) and event.is_error:
            report.tool_errors += 1
    if current:
        report.steps.append(Step(**current, tools=tuple(current_tools)))  # type: ignore[arg-type]
    usage = result.usage
    report.input_tokens, report.output_tokens, report.cache_read_tokens = usage.input_tokens, usage.output_tokens, usage.cache_read_tokens
    report.cost_usd = usage.cost_usd
    stamps = [e.ts for e in result.events if e.ts]
    report.seconds = (max(stamps) - min(stamps)) if stamps else 0.0
    report.citations = citations(result.text, repo)
    report.truncated = last_stop == "max_tokens"
    return report
