"""``aisdk transfer``: give another harness a project's tool kit (skills, MCP servers, instructions), pointed at the AIsdk
gateway, in a folder of its own for one run, as a transfer configuration says. It prints the folder, the variables to run
the harness with, and what it had to leave out. A wrong configuration exits with 2.

The key's variable is printed only with its stand-in value: a real key already set in this environment is never printed."""
import argparse
import json
import shlex
import sys
from typing import TextIO

from aisdk.contract.errors import ConfigError

DEFAULT_TRANSFER = "transfer.toml"
STAND_IN = "held-by-the-gateway"
RESULT_SCHEMA = 1  # the version of the --json result's shape (docs/schemas/transfer-result.v1.json)


def _shown(env: dict[str, str], key_env: str) -> dict[str, str]:
    """The variables to print: the key's variable only when it holds the stand-in (a real key is already in the environment)."""
    return {name: value for name, value in env.items() if name != key_env or value == STAND_IN}


def run_transfer(args: argparse.Namespace, out: TextIO = sys.stdout) -> int:
    """Run ``aisdk transfer``."""
    from aisdk.transfer import load_transfer_config, prepare

    try:
        config = load_transfer_config(args.config)
        if args.home:
            config = config.model_copy(update={"target": config.target.model_copy(update={"home": args.home})})
        result = prepare(config)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    env = _shown(result.env, config.gateway.key_env)
    if args.json:
        print(json.dumps({"schema": RESULT_SCHEMA, "harness": config.target.harness, "home": str(result.home), "env": env, "files": list(result.files),
                          "warnings": list(result.warnings)}, ensure_ascii=False, indent=2), file=out)
        return 0
    lines = [f"{config.target.harness}: written to {result.home}", "run it with:"]
    lines += [f"  export {name}={shlex.quote(value)}" for name, value in env.items()]
    lines += [f"files: {', '.join(result.files)}"]
    lines += [f"warning: {w}" for w in result.warnings]
    print("\n".join(lines), file=out)
    return 0


def add_transfer_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """``aisdk transfer`` on the CLI's sub-commands."""
    transfer = commands.add_parser("transfer", help="give another harness a project's skills, MCP servers and instructions")
    transfer.add_argument("--config", default=DEFAULT_TRANSFER, help=f"the transfer configuration (default {DEFAULT_TRANSFER})")
    transfer.add_argument("--home", help="the run's folder instead of the one in the file (new or empty)")
    transfer.add_argument("--json", action="store_true", help="print the result as JSON")
