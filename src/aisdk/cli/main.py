"""The command line: ``aisdk init`` writes a sample configuration, ``aisdk run`` runs an agent from one.

Exit codes of ``run``: 0 the run completed, 1 it failed (or the setup is wrong), 2 it stopped on the budget.
"""
import argparse
import asyncio
import sys
from pathlib import Path
from typing import Optional, Sequence

from aisdk import __version__
from aisdk.config_loader import build_agent, config_from_dict, load_config
from aisdk.contract.config import AgentConfig
from aisdk.contract.errors import AisdkError, ConfigError
from aisdk.contract.events import Event, RunResult, TextDelta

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


def _run(args: argparse.Namespace) -> int:
    live = _PrintText() if args.stream and not args.json else None
    try:
        config = _config_for(args)
        agent = build_agent(config.model_copy(update={"stream": config.stream or args.stream}),
                            tracers=[live] if live else ())
        result = asyncio.run(agent.run(args.task))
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
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command line; return the exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        return _init(args)
    if args.command == "run":
        return _run(args)
    parser.print_help()
    return 2
