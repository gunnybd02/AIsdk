"""The slice 9 docs are true: links exist, the README and sample gateway configurations load, the numbers the ADR takes from the two
experiments are the ones in their results, the README names the new commands, and nothing looks like a key."""
import json
import re
import tomllib
from pathlib import Path

from aisdk.config_loader import gateway_config_from_dict, load_gateway_config

REPO = Path(__file__).resolve().parents[1]
README = REPO / "README.md"
ADR = REPO / "docs" / "adr" / "0009-gateway.md"
EXAMPLE = REPO / "examples" / "gateway.toml"
TEXT = ADR.read_text(encoding="utf-8")


def vn(x: float, digits: int) -> str:
    return f"{x:.{digits}f}".replace(".", ",")


def test_links_in_the_readme_and_the_adr_point_at_files_that_exist():
    for doc in (README, ADR):
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target).exists(), f"{doc.name} links to missing {target}"


def test_the_sample_configuration_and_the_readme_block_load():
    config = load_gateway_config(EXAMPLE)
    assert config.max_usd == 5.0 and [r.match for r in config.routes] == ["deepseek/", "claude"] and config.host == "127.0.0.1"
    block = next(b for b in re.findall(r"```toml\n(.*?)```", README.read_text(encoding="utf-8"), re.S) if "[[routes]]" in b)
    readme = gateway_config_from_dict(tomllib.loads(block))
    assert readme.routes[0].hosts == ("deepinfra/fp8", "sail-research/fp4/us") and readme.max_usd == 5.0


def test_the_numbers_taken_from_the_experiments_are_theirs():
    proxy = json.loads((REPO / "docs" / "experiments" / "cc-proxy" / "results.json").read_text(encoding="utf-8"))
    replay = json.loads((REPO / "docs" / "experiments" / "cc-replay" / "results.json").read_text(encoding="utf-8"))
    prices = proxy["prices"]

    def recost(run):
        p = prices["deepinfra/fp8"]
        return sum(t["input"] * p["prompt"] + t["cache_read"] * p["cache_read"] + t["output"] * p["completion"] for t in run["per_turn"])

    arm = {a: [r for r in proxy["runs"] if r["arm"] == a] for a in ("none", "key", "pin")}
    real = {a: sum(r["calls_cost_usd"] for r in runs) for a, runs in arm.items()}
    same = {a: sum(recost(r) for r in runs) for a, runs in arm.items()}
    calls = sum(r["calls_cost_usd"] for r in replay["runs"])
    said = sum(r["claude_code_cost_usd"] for r in replay["runs"])
    for needle in (f"**{vn((1 - real['pin'] / real['none']) * 100, 1)}%**", f"**{vn((1 - same['pin'] / same['none']) * 100, 1)}%**",
                   f"({vn((1 - same['key'] / same['none']) * 100, 1)}%)", f"${vn(said, 2)}", f"${vn(calls, 4)}",
                   f"{vn(said / calls, 1)} lần", f"{len(prices)} host", f"{sum(r['turns'] for r in arm['pin'])} lượt",
                   f"không ghim: {sum(len(r['cold_turns']) for r in arm['none'])}", f"chỉ thêm khoá cache: {sum(len(r['cold_turns']) for r in arm['key'])}",
                   f"đổi host {sum(len(r['host_changes']) for r in arm['key'])} lần",
                   f"{len({h for r in arm['none'] for h in r['hosts']})} lần chạy rơi vào {len({h for r in arm['none'] for h in r['hosts']})} host"):
        assert needle in TEXT, needle
    assert sum(len(r["cold_turns"]) for r in arm["pin"]) == 0


def test_the_live_results_are_stated_with_their_numbers():
    for needle in ("3 lượt đều do DeepInfra", "512, 10880, 11008", "$0,00115", "5051", "$0,00063535725", "5038", "$0,00006178095",
                   "$0,000510345", "8,3 lần", "0,8 giây", "API Error: 402 aisdk gateway: the budget of $0.01 is spent"):
        assert needle in TEXT, needle
    assert abs(0.000510345 / 0.00006178095 - 8.26) < 0.01


def test_the_adr_gives_the_design_and_its_limits():
    for needle in ("`order`", "`only`", "allow_fallbacks", "402", "`127.0.0.1`", "allow_remote", "key_env", "`/v1/responses`",
                   "fp4", "Đánh đổi", "`thinking`"):
        assert needle in TEXT, needle


def test_the_readme_names_slice_9_the_commands_and_the_adr():
    text = README.read_text(encoding="utf-8")
    for needle in ("Lát 1 đến 9", "Lát 9, gateway cho mọi harness", "aisdk gateway serve", "aisdk gateway report",
                   "ANTHROPIC_BASE_URL=http://127.0.0.1:8787", "http://127.0.0.1:8787/v1", "0009-gateway.md", "examples/gateway.toml"):
        assert needle in text, needle


def test_nothing_in_the_new_docs_or_files_looks_like_a_key():
    pattern = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}")
    for path in (README, ADR, EXAMPLE, REPO / "tests" / "live" / "test_gateway_live.py", REPO / "src" / "aisdk" / "gateway.py"):
        assert not pattern.search(path.read_text(encoding="utf-8")), path
