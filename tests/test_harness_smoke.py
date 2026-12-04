"""The smoke runs: each harness answered one small task through the AIsdk gateway, every model call on the host its route pins,
with its cost in the ledger, at the harness versions the experiment pins, and no key in the file."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments"))
import cc_replay as cr  # noqa: E402
import harnesses as hs  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
RAW = (REPO / "docs" / "experiments" / "harnesses" / "smoke.json").read_text(encoding="utf-8")
DATA = json.loads(RAW)
KEY = re.compile(r"sk-or-v1-[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")
SERVED = {"openai/flex": {"OpenAI", "tier:flex"}, cr.PIN_HOST: {"DeepInfra"}}  # what the ledger names for each pinned host


def test_each_harness_ran_with_each_of_its_models():
    pairs = {(r["harness"], r["model"]) for r in DATA["runs"]}
    assert pairs == {("codex", "openai/gpt-6-luna"), ("claude-code", "openai/gpt-6-luna"), ("dsh", cr.MODEL), ("claude-code", cr.MODEL)}
    assert DATA["versions"] == {name: h.version for name, h in hs.HARNESSES.items()}


def test_every_run_reached_the_model_through_the_gateway_on_its_pinned_host_with_a_cost():
    for r in DATA["runs"]:
        assert r["ended"] == "exit 0" and r["calls"] > 0 and r["cost_usd"] > 0 and r["unpriced"] == 0, r["harness"]
        assert set(r["hosts"]) <= SERVED[r["host"]], (r["harness"], r["hosts"])
        assert r["wire"] == hs.HARNESSES[r["harness"]].wire and r["solved"], r["harness"]


def test_the_only_refused_calls_are_the_deferred_tools_the_anthropic_wire_cli_tries_on_other_models():
    for r in DATA["runs"]:
        for failed in r["failed_calls"]:
            assert r["harness"] == "claude-code" and "Deferred custom tools" in failed, (r["harness"], failed)


def test_nothing_in_the_smoke_results_looks_like_a_key():
    assert not KEY.search(RAW)
