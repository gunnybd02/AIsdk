"""``aisdk gateway``: ``serve`` runs the local gateway that agent harnesses point at (it pins hosts, marks the cache, keeps a ledger
of real costs and stops at a budget); ``report`` sums its ledger up by model and host, by agent, or by session (one run of a
harness). A wrong gateway configuration exits with 2.

Token columns: ``prefill`` is every call's whole prompt added up, what the calls sent again and again; ``cached`` is the part
read from the cache; ``fresh`` is the part neither read from nor written to it, paid at the full input price. A high cache hit
rate does not make a run cheap if its prefill is large: look at both. ``unfinished`` counts the streamed answers that did not
reach their closing event (the upstream or the harness hung up first): the upstream may not have said what they cost.
``empty`` counts the answers taken as a success that carried no token and no cost (a refusal sent as an empty stream):
nothing is charged for them; they are among the calls without a cost.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional, TextIO

from aisdk.config_loader import load_gateway_config
from aisdk.contract.errors import ConfigError
from aisdk.contract.gateway import GatewayConfig

DEFAULT_GATEWAY = "gateway.toml"
REPORT_SCHEMA = 1  # the version of a --json row's shape (docs/schemas/report-row.v1.json): a change other than an addition is 2


def _gateway_config(args: argparse.Namespace) -> GatewayConfig:
    config = load_gateway_config(args.config)
    changes = {k: v for k, v in (("listen", getattr(args, "listen", None)), ("ledger", getattr(args, "ledger", None)),
                                 ("max_usd", getattr(args, "max_usd", None))) if v is not None}
    if changes:
        from aisdk.config_loader import gateway_config_from_dict
        config = gateway_config_from_dict({**config.model_dump(mode="json"), **changes}, source=args.config)
    return config


def _serve(args: argparse.Namespace, out: TextIO = sys.stdout) -> int:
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


def _hit(rate: Optional[float]) -> str:
    return "-" if rate is None else f"{rate:.0%}"


def _unfinished(rows: list) -> str:
    """The total line's notes: streamed answers that did not reach their closing event (their cost may be missing), and empty
    answers (taken as a success with no token and no cost: a refusal, nothing charged)."""
    count, empty = sum(r.unfinished for r in rows), sum(r.empty for r in rows)
    return ((f", {count} streams cut short (their cost may be missing)" if count else "")
            + (f", {empty} empty answers (no token, nothing charged)" if empty else ""))


def _as_json(rows: list, **extra: bool) -> str:
    out = []
    for r in rows:
        item = {"schema": REPORT_SCHEMA, **vars(r), "hit_rate": r.hit_rate, "fresh_tokens": r.fresh_tokens}
        if isinstance(item.get("models"), set):
            item["models"] = sorted(item["models"])
        out.append({**item, **{k: getattr(r, k) for k in extra}})
    return json.dumps(out, ensure_ascii=False, indent=2)


def _report(args: argparse.Namespace) -> int:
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
    if args.by == "session":
        return _report_sessions(calls, args.json)
    rows = summarize(calls)
    if args.json:
        print(_as_json(rows))
        return 0
    print(f"{'model':<40} {'host':<18} {'calls':>5} {'prefill':>9} {'cached':>9} {'hit':>5} {'fresh':>8} {'out':>7} {'cost $':>10} "
          f"{'moves':>5} {'refused':>7} {'errors':>6} {'unfinished':>10} {'empty':>5}")
    for r in rows:
        print(f"{r.model[:40]:<40} {r.host[:18]:<18} {r.calls:>5} {r.input_tokens:>9} {r.cache_read_tokens:>9} {_hit(r.hit_rate):>5} "
              f"{r.fresh_tokens:>8} {r.output_tokens:>7} {r.cost_usd:>10.6f} {r.host_changes:>5} {r.refused:>7} {r.errors:>6} {r.unfinished:>10} {r.empty:>5}")
    total_in = sum(r.input_tokens for r in rows)
    hit = f"{sum(r.cache_read_tokens for r in rows) / total_in:.0%}" if total_in else "-"
    print(f"total: {len(calls)} calls, ${sum(r.cost_usd for r in rows):.6f}, cache hit {hit}, "
          f"{sum(r.host_changes for r in rows)} host changes, {sum(r.refused for r in rows)} refused, "
          f"{sum(r.unpriced for r in rows)} without a cost" + _unfinished(rows))
    return 0


def _report_agents(calls: list, as_json: bool) -> int:
    from aisdk.core.gateway import summarize_agents

    rows = summarize_agents(calls)
    if as_json:
        print(_as_json(rows))
        return 0
    print(f"{'agent (first line of its system prompt)':<62} {'calls':>5} {'prefill':>9} {'cached':>9} {'hit':>5} {'written':>8} "
          f"{'out':>7} {'cost $':>10}")
    for r in rows:
        print(f"{r.agent[:62]:<62} {r.calls:>5} {r.input_tokens:>9} {r.cache_read_tokens:>9} {_hit(r.hit_rate):>5} "
              f"{r.cache_write_tokens:>8} {r.output_tokens:>7} {r.cost_usd:>10.6f}")
    print(f"total: {len(rows)} agents, {len(calls)} calls, ${sum(r.cost_usd for r in rows):.6f}")
    return 0


def _report_sessions(calls: list, as_json: bool) -> int:
    from aisdk.core.gateway import summarize_sessions

    rows = summarize_sessions(calls)
    if as_json:
        print(_as_json(rows, prefill_per_call=True))
        return 0
    print(f"{'session':<12} {'started (UTC)':<19} {'calls':>5} {'prefill':>10} {'per call':>8} {'cached':>10} {'hit':>5} {'fresh':>8} "
          f"{'out':>7} {'cost $':>10} {'unfinished':>10} {'empty':>5}")
    for r in rows:
        started = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(r.started))
        print(f"{r.session:<12} {started:<19} {r.calls:>5} {r.input_tokens:>10} {round(r.prefill_per_call or 0):>8} "
              f"{r.cache_read_tokens:>10} {_hit(r.hit_rate):>5} {r.fresh_tokens:>8} {r.output_tokens:>7} {r.cost_usd:>10.6f} {r.unfinished:>10} {r.empty:>5}")
    print(f"total: {len(rows)} sessions, {len(calls)} calls, prefill {sum(r.input_tokens for r in rows)} tokens "
          f"(fresh {sum(r.fresh_tokens for r in rows)}), ${sum(r.cost_usd for r in rows):.6f}"
          + _unfinished(rows) + ("; '-' holds the calls that named no session" if any(r.session == "-" for r in rows) else ""))
    return 0


def add_gateway_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """``aisdk gateway serve`` and ``aisdk gateway report`` on the CLI's sub-commands."""
    gateway = commands.add_parser("gateway", help="the local gateway that agent harnesses point at")
    gateway_commands = gateway.add_subparsers(dest="gateway_command", required=True)
    serve = gateway_commands.add_parser("serve", help="run the gateway until Ctrl-C")
    serve.add_argument("--config", default=DEFAULT_GATEWAY, help=f"the gateway configuration (default {DEFAULT_GATEWAY})")
    serve.add_argument("--listen", help="host:port instead of the one in the file")
    serve.add_argument("--ledger", help="the ledger file instead of the one in the file")
    serve.add_argument("--max-usd", type=float, dest="max_usd", help="the budget instead of the one in the file")
    serve.add_argument("--quiet", action="store_true", help="do not print a line per call")
    report = gateway_commands.add_parser("report", help="sum the gateway's ledger up by model and host, by agent or by session")
    report.add_argument("--config", default=DEFAULT_GATEWAY, help=f"the gateway configuration (default {DEFAULT_GATEWAY})")
    report.add_argument("--ledger", help="read this ledger file instead of the configuration's")
    report.add_argument("--json", action="store_true", help="print the rows as JSON")
    report.add_argument("--by", choices=["host", "agent", "session"], default="host",
                        help="sum up by model and host (default); by agent: the main agent of a harness and each subagent; "
                             "by session: one row per run, with the prefill it sent in all")


def run_gateway(args: argparse.Namespace) -> int:
    """Run ``aisdk gateway serve`` or ``aisdk gateway report``."""
    return _serve(args) if args.gateway_command == "serve" else _report(args)
