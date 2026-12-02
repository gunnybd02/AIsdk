"""The command line: ``aisdk init`` writes a sample configuration, ``aisdk run`` runs an agent from one.

``aisdk run --session ID`` carries on a saved conversation; ``aisdk memory list|forget`` looks after the saved notes.

Exit codes of ``run``: 0 the run completed, 1 it failed (or the setup is wrong), 2 it stopped on the budget.
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Optional, Sequence, TextIO

from aisdk import __version__
from aisdk.adapters.filememory import FileMemoryStore
from aisdk.config_loader import build_agent, config_from_dict, load_config, open_agent
from aisdk.contract.config import AgentConfig
from aisdk.contract.errors import AisdkError, ConfigError
from aisdk.contract.events import Event, RunResult, TextDelta
from aisdk.core.memory import describe
from aisdk.ports.approval import ApprovalDecision, ApprovalRequest, Approver
from aisdk.ports.tracer import Tracer

DEFAULT_CONFIG = "aisdk.toml"

SAMPLE_CONFIG = '''\
# AIsdk configuration. Change the model here, not in your code.
model = "anthropic/claude-sonnet-5-5"      # provider/name; the key is read from ANTHROPIC_API_KEY
# fallback = ["openai/some-model"]         # tried in order when the model above fails for good
system = "You are a careful assistant."
max_tokens = 4096
stream = false
# tools = ["my_tools:search_orders"]       # module:function; a plain function becomes a tool

[budget]                                   # a run stops at the first cap it reaches
max_steps = 25
# max_tokens = 200000
# max_seconds = 120
# max_usd = 0.50                           # needs a price for the model, below

[cache]
mode = "auto"                              # "none" turns prompt caching off
ttl = "5m"                                 # "1h" keeps a prefix longer, and costs more to write

[retry]
max_attempts = 3
base_delay_s = 0.5
max_delay_s = 30.0
timeout_s = 60.0

# Prices change often and the SDK ships none. Put the ones from your provider's page; these numbers are an example.
# [prices."anthropic/claude-sonnet-5-5"]
# input_per_mtok = 1.0
# output_per_mtok = 5.0
'''


def _usage_line(result: RunResult) -> str:
    usage = result.usage
    rate = usage.cache_hit_rate
    cache = f"{rate:.0%}" if rate is not None else "n/a"
    cost = f"${usage.cost_usd:.4f}" if usage.cost_usd is not None else "unknown"
    return (f"[{result.stop}] steps: {result.steps}  tokens: {usage.input_tokens} in / {usage.output_tokens} out  "
            f"cache hit: {cache}  cost: {cost}")


def _config_for(args: argparse.Namespace) -> AgentConfig:
    path = Path(args.config)
    if path.exists():
        config = load_config(path)
        return config.model_copy(update={"model": args.model, "fallback": ()}) if args.model else config
    if args.model:
        return config_from_dict({"model": args.model})
    raise ConfigError(f"no configuration found at {path}: run `aisdk init`, or give --model provider/name")


def _init(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if path.exists() and not args.force:
        print(f"{path} already exists; use --force to overwrite it", file=sys.stderr)
        return 1
    path.write_text(SAMPLE_CONFIG, encoding="utf-8")
    print(f"wrote {path}")
    return 0


class _PrintText:
    """A tracer that prints the text of the answer as it comes, for ``--stream``."""

    def __init__(self) -> None:
        self.printed = False

    def on_event(self, event: Event) -> None:
        if isinstance(event, TextDelta):
            print(event.text, end="", flush=True)
            self.printed = True


class TerminalApprover:
    """Asks the person at the terminal, on stderr, and reads ``y`` or ``n`` from stdin.

    With no terminal (stdin is a pipe or a file) there is nobody to ask, so the answer is no: a call that needs a
    person never runs by accident in a script. ``--approval allow`` is how a script says it trusts the agent.
    """

    def __init__(self, stdin: TextIO, stderr: TextIO) -> None:
        self._stdin = stdin
        self._stderr = stderr

    async def ask(self, request: ApprovalRequest) -> ApprovalDecision:
        if not getattr(self._stdin, "isatty", lambda: False)():
            return ApprovalDecision(approved=False, by="terminal",
                                    reason="there is no terminal to ask; run with --approval allow to approve in scripts")
        arguments = json.dumps(request.arguments, ensure_ascii=False)
        why = f" ({request.reason})" if request.reason else ""
        print(f"\nAllow {request.name}({arguments}){why}? [y/N] ", end="", file=self._stderr, flush=True)
        answer = await asyncio.to_thread(self._stdin.readline)
        if not answer:
            return ApprovalDecision(approved=False, by="terminal", reason="no answer: the input ended")
        if answer.strip().lower() in ("y", "yes"):
            return ApprovalDecision(approved=True, by="terminal")
        return ApprovalDecision(approved=False, by="terminal", reason="refused by the user")


class _Fixed:
    """An approver that always gives the same answer: ``--approval allow`` and ``--approval deny``."""

    def __init__(self, approved: bool) -> None:
        self._approved = approved

    async def ask(self, request: ApprovalRequest) -> ApprovalDecision:
        return ApprovalDecision(approved=self._approved, by="--approval",
                                reason="" if self._approved else "refused by --approval deny")


def _approver_for(args: argparse.Namespace) -> Approver:
    if args.approval == "allow":
        return _Fixed(True)
    if args.approval == "deny":
        return _Fixed(False)
    return TerminalApprover(sys.stdin, sys.stderr)


async def _run_with_mcp(config: AgentConfig, task: str, tracers: Sequence[Tracer], approver: Approver,
                        session: Optional[str] = None) -> RunResult:
    async with open_agent(config, tracers=tracers, approver=approver) as agent:
        return await agent.run(task, **_session_kwargs(session))


def _session_kwargs(session: Optional[str]) -> dict:
    return {"session": session} if session else {}


def _memory_store(args: argparse.Namespace) -> FileMemoryStore:
    config = _config_for(args)
    if not config.memory.dir:
        raise ConfigError("the configuration has no [memory] dir: there is no memory to look at")
    return FileMemoryStore(config.memory.dir)


def _memory(args: argparse.Namespace) -> int:
    try:
        store = _memory_store(args)
        if args.memory_command == "forget":
            if asyncio.run(store.delete(args.id)):
                print(f"forgot {args.id}")
                return 0
            print(f"there is no note with id {args.id!r}", file=sys.stderr)
            return 1
        items = asyncio.run(store.list())
    except AisdkError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps([i.model_dump(mode="json") for i in items], ensure_ascii=False, indent=2))
    else:
        for item in items:
            print(describe(item))
        if not items:
            print("no notes", file=sys.stderr)
    return 0


def _run(args: argparse.Namespace) -> int:
    live = _PrintText() if args.stream and not args.json else None
    try:
        config = _config_for(args)
        config = config.model_copy(update={"stream": config.stream or args.stream})
        approver = _approver_for(args)
        if config.mcp:  # starting the servers needs the event loop the run uses
            result = asyncio.run(_run_with_mcp(config, args.task, [live] if live else (), approver, args.session))
        else:
            agent = build_agent(config, tracers=[live] if live else (), approver=approver)
            result = asyncio.run(agent.run(args.task, **_session_kwargs(args.session)))
    except AisdkError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(result.model_dump_json(indent=2))
    else:
        if live is not None and live.printed:
            print()  # the text was already shown while it came: only end its line
        else:
            print(result.text)
        print(_usage_line(result), file=sys.stderr)
        if result.error:
            print(f"error: {result.error}", file=sys.stderr)
    return {"completed": 0, "budget": 2}.get(result.stop, 1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aisdk", description="Run an agent from a configuration file.")
    parser.add_argument("--version", action="version", version=f"aisdk {__version__}")
    commands = parser.add_subparsers(dest="command")
    init = commands.add_parser("init", help="write a sample configuration")
    init.add_argument("path", nargs="?", default=DEFAULT_CONFIG, help=f"where to write it (default {DEFAULT_CONFIG})")
    init.add_argument("--force", action="store_true", help="overwrite a file that is already there")
    run = commands.add_parser("run", help="run an agent on a task")
    run.add_argument("task", help="what the agent should do")
    run.add_argument("--config", default=DEFAULT_CONFIG, help=f"the configuration file (default {DEFAULT_CONFIG})")
    run.add_argument("--model", help="use this model instead of the one in the file, for example echo/demo")
    run.add_argument("--stream", action="store_true", help="ask the provider for the answer in pieces")
    run.add_argument("--json", action="store_true", help="print the whole result, with every event, as JSON")
    run.add_argument("--approval", choices=["ask", "allow", "deny"], default="ask",
                     help="what to do with a tool call the policy marks `ask`: ask at the terminal (the default; "
                          "refused when there is no terminal), approve all, or refuse all")
    run.add_argument("--session", metavar="ID", help="carry on the saved conversation with this id, and save it again "
                                                     "(needs [session] dir in the configuration)")
    memory = commands.add_parser("memory", help="look at the agent's saved notes")
    memory.add_argument("--config", default=DEFAULT_CONFIG, help=f"the configuration file (default {DEFAULT_CONFIG})")
    memory.add_argument("--model", help=argparse.SUPPRESS)
    memory_commands = memory.add_subparsers(dest="memory_command", required=True)
    listing = memory_commands.add_parser("list", help="list the notes, newest first")
    listing.add_argument("--json", action="store_true", help="print them as JSON")
    forget = memory_commands.add_parser("forget", help="delete a note")
    forget.add_argument("id", help="the id shown by `aisdk memory list`")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command line; return the exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        return _init(args)
    if args.command == "run":
        return _run(args)
    if args.command == "memory":
        args.json = getattr(args, "json", False)
        return _memory(args)
    parser.print_help()
    return 2
