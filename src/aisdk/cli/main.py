"""The command line: ``aisdk init`` writes a sample configuration, ``aisdk run`` runs an agent from one.

``aisdk run --session ID`` carries on a saved conversation; ``aisdk memory list|forget`` looks after the saved notes.

Exit codes of ``run`` and ``resume``: 0 the run completed, 1 it failed (or the setup is wrong), 2 it stopped on the budget,
3 it paused to wait for an approval, 4 its answer was cut at ``max_tokens``, 5 its final answer never fit the output schema
(``--output-schema`` or ``[output]``; the output is printed as JSON). ``aisdk runs`` lists the saved durable runs.

``aisdk gateway serve`` runs the local gateway that agent harnesses point at (it pins hosts, marks the cache, keeps a ledger of
real costs and stops at a budget); ``aisdk gateway report`` sums its ledger up. A wrong gateway configuration exits with 2.
"""
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Sequence, TextIO

from aisdk import __version__
from aisdk.adapters.filememory import FileMemoryStore
from aisdk.adapters.filerun import FileRunStore
from aisdk.config_loader import build_agent, config_from_dict, load_config, load_gateway_config, open_agent
from aisdk.contract.config import AgentConfig
from aisdk.contract.output import OutputConfig
from aisdk.contract.errors import AisdkError, ConfigError
from aisdk.contract.events import Event, RunResult, TextDelta
from aisdk.core.memory import describe
from aisdk.ports.approval import ApprovalDecision, ApprovalRequest, Approver
from aisdk.ports.tracer import Tracer

DEFAULT_CONFIG = "aisdk.toml"
DEFAULT_RUNS = ".aisdk/runs"
DEFAULT_GATEWAY = "gateway.toml"

SAMPLE_CONFIG = '''\
# AIsdk configuration. Change the model here, not in your code.
model = "anthropic/claude-sonnet-5-5"      # provider/name; the key is read from ANTHROPIC_API_KEY
# fallback = ["openai/some-model"]         # tried in order when the model above fails for good
system = "You are a careful assistant."
max_tokens = 4096
# on_max_tokens = "continue"               # an answer cut at max_tokens: "stop" ends the run as truncated, "continue"
# max_continuations = 2                    # asks the model to go on, this many times in a row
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


def _approver_for(args: argparse.Namespace, config: Optional[AgentConfig] = None) -> Optional[Approver]:
    if args.approval == "ask" and config is not None and config.durable.dir:
        return None  # a durable run has nobody to ask now: the run pauses, and `aisdk resume` gives the answer later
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


EXIT_CODES = {"completed": 0, "budget": 2, "paused": 3, "truncated": 4, "invalid_output": 5}


def _with_output_flags(config: AgentConfig, args: argparse.Namespace) -> AgentConfig:
    """``--output-schema`` and ``--output-mode`` over the configuration's ``[output]``."""
    schema, mode = getattr(args, "output_schema", None), getattr(args, "output_mode", None)
    if schema is None and mode is None:
        return config
    if schema is not None:
        base = config.output.model_dump(exclude={"json_schema", "schema_file", "model"}) if config.output else {}
        output = OutputConfig(**{**base, "schema_file": schema, **({"mode": mode} if mode else {})})
    elif config.output is None:
        raise ConfigError("--output-mode needs an output schema: --output-schema FILE, or [output] in the configuration")
    else:
        output = config.output.model_copy(update={"mode": mode})
    return config.model_copy(update={"output": output})


def _print_answer(result: RunResult) -> None:
    output = getattr(result, "output", None)  # a stand-in result in a test may not have it
    if output is not None:
        print(json.dumps(output, ensure_ascii=False, indent=2))
    else:
        print(result.text)


def _say_truncated(result: RunResult) -> None:
    """Tell the person that the answer stopped at ``max_tokens``, so it may end in the middle."""
    if result.stop != "truncated":
        return
    print("the answer was cut at max_tokens: raise max_tokens, or set on_max_tokens = \"continue\"", file=sys.stderr)


def _run(args: argparse.Namespace) -> int:
    live = _PrintText() if args.stream and not args.json else None
    try:
        config = _with_output_flags(_config_for(args), args)
        config = config.model_copy(update={"stream": config.stream or args.stream})
        if getattr(args, "durable", False) and not config.durable.dir:
            config = config.model_copy(update={"durable": config.durable.model_copy(update={"dir": DEFAULT_RUNS})})
        approver = _approver_for(args, config)
        if config.mcp:  # starting the servers needs the event loop the run uses
            result = asyncio.run(_run_with_mcp(config, args.task, [live] if live else (), approver, args.session))
        else:
            agent = build_agent(config, tracers=[live] if live else (), approver=approver)
            result = asyncio.run(agent.run(args.task, **_session_kwargs(args.session)))
    except AisdkError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    _say_truncated(result)
    if args.json:
        print(result.model_dump_json(indent=2))
    else:
        if live is not None and live.printed and getattr(result, "output", None) is None:
            print()  # the text was already shown while it came: only end its line
        else:
            if live is not None and live.printed:
                print()
            _print_answer(result)
        print(_usage_line(result), file=sys.stderr)
        if result.error:
            print(f"error: {result.error}", file=sys.stderr)
        _say_paused(result)
    return EXIT_CODES.get(result.stop, 1)


def _say_paused(result: RunResult) -> None:
    """Tell the person what a paused run waits for and the command that answers it."""
    if result.stop != "paused":
        return
    for item in result.pending:
        arguments = json.dumps(item.call.arguments, ensure_ascii=False)
        why = f" ({item.reason})" if item.reason else ""
        print(f"waiting for approval: {item.call.name}({arguments}) [{item.call.id}]{why}", file=sys.stderr)
    first = result.pending[0].call.id if result.pending else "CALL_ID"
    print(f"carry on with: aisdk resume {result.run_id} --approve {first}   (or --deny {first})", file=sys.stderr)


def _resume(args: argparse.Namespace) -> int:
    decisions = {**{call_id: True for call_id in args.approve}, **{call_id: False for call_id in args.deny}}
    if len(decisions) != len(args.approve) + len(args.deny):
        print("error: a call cannot be both approved and refused", file=sys.stderr)
        return 1

    async def go(agent: Any) -> RunResult:
        return await agent.resume(args.run_id, decisions=decisions)

    try:
        config = _config_for(args)
        if getattr(args, "durable", False) and not config.durable.dir:
            config = config.model_copy(update={"durable": config.durable.model_copy(update={"dir": DEFAULT_RUNS})})
        if not config.durable.dir:
            raise ConfigError("the configuration has no [durable] dir: there are no saved runs to resume")
        approver = _approver_for(args, config)
        result = asyncio.run(_with_agent(config, approver, go))
    except AisdkError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    _say_truncated(result)
    if args.json:
        print(result.model_dump_json(indent=2))
    else:
        _print_answer(result)
        print(_usage_line(result), file=sys.stderr)
        if result.error:
            print(f"error: {result.error}", file=sys.stderr)
        _say_paused(result)
    return EXIT_CODES.get(result.stop, 1)


async def _with_agent(config: AgentConfig, approver: Optional[Approver], call: Callable[[Any], Awaitable[RunResult]]) -> RunResult:
    if config.mcp:
        async with open_agent(config, approver=approver) as agent:
            return await call(agent)
    return await call(build_agent(config, approver=approver))


def _runs(args: argparse.Namespace) -> int:
    try:
        config = _config_for(args)
        if not config.durable.dir:
            raise ConfigError("the configuration has no [durable] dir: there are no saved runs")
        found = asyncio.run(_list_runs(config, args.status))
    except AisdkError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps([c.model_dump(mode="json", exclude={"messages", "done_results"}) for c in found],
                         ensure_ascii=False, indent=2))
        return 0
    for c in found:
        waiting = f"  waiting for {', '.join(p.call.id for p in c.pending)}" if c.pending else ""
        print(f"{c.run_id}  {c.status:<8} steps {c.steps}  {c.task[:50]!r}{waiting}")
    if not found:
        print("no runs", file=sys.stderr)
    return 0


async def _list_runs(config: AgentConfig, status: Optional[str]) -> list:
    store = FileRunStore(config.durable.dir)  # type: ignore[arg-type]
    found = [c for c in [await store.load(i) for i in await store.list()] if c is not None]
    return sorted((c for c in found if status is None or c.status == status), key=lambda c: (-c.updated_at, c.run_id))


def _gateway_config(args: argparse.Namespace):
    config = load_gateway_config(args.config)
    changes = {k: v for k, v in (("listen", getattr(args, "listen", None)), ("ledger", getattr(args, "ledger", None)),
                                 ("max_usd", getattr(args, "max_usd", None))) if v is not None}
    if changes:
        from aisdk.config_loader import gateway_config_from_dict
        config = gateway_config_from_dict({**config.model_dump(mode="json"), **changes}, source=args.config)
    return config


def _gateway_serve(args: argparse.Namespace, out: TextIO = sys.stdout) -> int:
    from aisdk.gateway import Gateway

    try:
        config = _gateway_config(args)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    gateway = Gateway(config, log=None if args.quiet else lambda line: print(line, file=sys.stderr, flush=True))
    try:
        gateway.start()
    except OSError as e:
        print(f"error: cannot listen on {config.listen}: {e.strerror or e}", file=sys.stderr)
        return 1
    key = next((f"from {name}" for name in config.key_env if os.environ.get(name)), "passed on from each caller")
    budget = f"${config.max_usd:.2f} (spent ${gateway.ledger.spent:.4f} so far)" if config.max_usd else "none"
    lines = [f"aisdk gateway on {gateway.base_url} -> {config.upstream}", f"  key: {key}", f"  budget: {budget}",
             f"  ledger: {gateway.ledger.path}", f"  cache marks: {config.cache.marks}, cache key: {'on' if config.cache.key else 'off'}"]
    lines += [f"  route: {r.match} -> {', '.join(r.hosts)}{' (then any host)' if r.fallbacks else ''}" for r in config.routes] or \
        ["  route: none (every model goes where the upstream sends it)"]
    lines += ["Point a harness at it:", f"  Claude Code: ANTHROPIC_BASE_URL={gateway.base_url}",
              f"  opencode and OpenAI-style tools: base URL {gateway.base_url}/v1", "Stop with Ctrl-C."]
    print("\n".join(lines), file=out, flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        gateway.close()
    return 0


def _gateway_report(args: argparse.Namespace) -> int:
    from aisdk.core.gateway import read_ledger, summarize

    try:
        ledger = Path(args.ledger) if args.ledger else Path(load_gateway_config(args.config).ledger)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not ledger.exists():
        print(f"error: no ledger at {ledger}: no call went through the gateway yet", file=sys.stderr)
        return 1
    calls = read_ledger(ledger.read_text(encoding="utf-8").splitlines())
    if args.by == "agent":
        return _report_agents(calls, args.json)
    rows = summarize(calls)
    if args.json:
        print(json.dumps([{**vars(r), "hit_rate": r.hit_rate} for r in rows], ensure_ascii=False, indent=2))
        return 0
    print(f"{'model':<40} {'host':<18} {'calls':>5} {'in':>9} {'cached':>9} {'hit':>5} {'out':>7} {'cost $':>10} {'moves':>5} "
          f"{'refused':>7} {'errors':>6}")
    for r in rows:
        hit = "-" if r.hit_rate is None else f"{r.hit_rate:.0%}"
        print(f"{r.model[:40]:<40} {r.host[:18]:<18} {r.calls:>5} {r.input_tokens:>9} {r.cache_read_tokens:>9} {hit:>5} "
              f"{r.output_tokens:>7} {r.cost_usd:>10.6f} {r.host_changes:>5} {r.refused:>7} {r.errors:>6}")
    total_in = sum(r.input_tokens for r in rows)
    hit = f"{sum(r.cache_read_tokens for r in rows) / total_in:.0%}" if total_in else "-"
    print(f"total: {len(calls)} calls, ${sum(r.cost_usd for r in rows):.6f}, cache hit {hit}, "
          f"{sum(r.host_changes for r in rows)} host changes, {sum(r.refused for r in rows)} refused, "
          f"{sum(r.unpriced for r in rows)} without a cost")
    return 0


def _report_agents(calls: list, as_json: bool) -> int:
    from aisdk.core.gateway import summarize_agents

    rows = summarize_agents(calls)
    if as_json:
        print(json.dumps([{**vars(r), "models": sorted(r.models), "hit_rate": r.hit_rate} for r in rows], ensure_ascii=False, indent=2))
        return 0
    print(f"{'agent (first line of its system prompt)':<62} {'calls':>5} {'in':>9} {'cached':>9} {'hit':>5} {'written':>8} "
          f"{'out':>7} {'cost $':>10}")
    for r in rows:
        hit = "-" if r.hit_rate is None else f"{r.hit_rate:.0%}"
        print(f"{r.agent[:62]:<62} {r.calls:>5} {r.input_tokens:>9} {r.cache_read_tokens:>9} {hit:>5} {r.cache_write_tokens:>8} "
              f"{r.output_tokens:>7} {r.cost_usd:>10.6f}")
    print(f"total: {len(rows)} agents, {len(calls)} calls, ${sum(r.cost_usd for r in rows):.6f}")
    return 0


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
    run.add_argument("--durable", action="store_true",
                     help=f"keep a checkpoint of the run so it can be resumed (in {DEFAULT_RUNS} unless the configuration "
                          "has [durable] dir); a call that needs approval then pauses the run (exit code 3)")
    run.add_argument("--output-schema", metavar="FILE", help="a JSON Schema file the final answer must fit; the answer is "
                                                            "printed as JSON, and the exit code is 5 if it never fits")
    run.add_argument("--output-mode", choices=["tool", "native", "prompted"],
                     help="how the model is asked for it: an output tool (default), the provider's JSON schema mode, or JSON "
                          "in the text")
    resume = commands.add_parser("resume", help="carry on a durable run that was interrupted or paused")
    resume.add_argument("run_id", help="the id shown by `aisdk runs`")
    resume.add_argument("--approve", action="append", default=[], metavar="CALL_ID", help="approve a call the run waits for")
    resume.add_argument("--deny", action="append", default=[], metavar="CALL_ID", help="refuse a call the run waits for")
    resume.add_argument("--config", default=DEFAULT_CONFIG, help=f"the configuration file (default {DEFAULT_CONFIG})")
    resume.add_argument("--model", help=argparse.SUPPRESS)
    resume.add_argument("--durable", action="store_true", help=argparse.SUPPRESS)
    resume.add_argument("--json", action="store_true", help="print the whole result as JSON")
    resume.add_argument("--approval", choices=["ask", "allow", "deny"], default="ask",
                        help="what to do with a NEW call the policy marks `ask`: pause again (the default), approve, refuse")
    runs = commands.add_parser("runs", help="list the saved durable runs")
    runs.add_argument("--config", default=DEFAULT_CONFIG, help=f"the configuration file (default {DEFAULT_CONFIG})")
    runs.add_argument("--model", help=argparse.SUPPRESS)
    runs.add_argument("--status", choices=["running", "paused", "finished"], help="only runs with this status")
    runs.add_argument("--json", action="store_true", help="print them as JSON")
    memory = commands.add_parser("memory", help="look at the agent's saved notes")
    memory.add_argument("--config", default=DEFAULT_CONFIG, help=f"the configuration file (default {DEFAULT_CONFIG})")
    memory.add_argument("--model", help=argparse.SUPPRESS)
    memory_commands = memory.add_subparsers(dest="memory_command", required=True)
    listing = memory_commands.add_parser("list", help="list the notes, newest first")
    listing.add_argument("--json", action="store_true", help="print them as JSON")
    forget = memory_commands.add_parser("forget", help="delete a note")
    forget.add_argument("id", help="the id shown by `aisdk memory list`")
    gateway = commands.add_parser("gateway", help="the local gateway that agent harnesses point at")
    gateway_commands = gateway.add_subparsers(dest="gateway_command", required=True)
    serve = gateway_commands.add_parser("serve", help="run the gateway until Ctrl-C")
    serve.add_argument("--config", default=DEFAULT_GATEWAY, help=f"the gateway configuration (default {DEFAULT_GATEWAY})")
    serve.add_argument("--listen", help="host:port instead of the one in the file")
    serve.add_argument("--ledger", help="the ledger file instead of the one in the file")
    serve.add_argument("--max-usd", type=float, dest="max_usd", help="the budget instead of the one in the file")
    serve.add_argument("--quiet", action="store_true", help="do not print a line per call")
    report = gateway_commands.add_parser("report", help="sum the gateway's ledger up by model and host")
    report.add_argument("--config", default=DEFAULT_GATEWAY, help=f"the gateway configuration (default {DEFAULT_GATEWAY})")
    report.add_argument("--ledger", help="read this ledger file instead of the configuration's")
    report.add_argument("--json", action="store_true", help="print the rows as JSON")
    report.add_argument("--by", choices=["host", "agent"], default="host",
                        help="sum up by model and host (default), or by agent: the main agent of a harness and each subagent")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command line; return the exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        return _init(args)
    if args.command == "run":
        return _run(args)
    if args.command == "resume":
        return _resume(args)
    if args.command == "runs":
        return _runs(args)
    if args.command == "memory":
        args.json = getattr(args, "json", False)
        return _memory(args)
    if args.command == "gateway":
        return _gateway_serve(args) if args.gateway_command == "serve" else _gateway_report(args)
    parser.print_help()
    return 2
