"""The observation guide works as written: each configuration block of docs/observe.md and examples/observe-aisdlc.toml loads,
and run through the gateway with a fake upstream gives the records the guide describes; the docs index and the changelog
point at the guide."""
import json
import re
import tomllib
from pathlib import Path

from test_gateway_observe import Upstream, run

from aisdk.config_loader import gateway_config_from_dict

REPO = Path(__file__).resolve().parents[1]
GUIDE = (REPO / "docs" / "observe.md").read_text(encoding="utf-8")
EXAMPLE = REPO / "examples" / "observe-aisdlc.toml"
BLOCKS = re.findall(r"```toml\n(.*?)```", GUIDE, re.S)


def block(holding: str) -> dict:
    return tomllib.loads(next(b for b in BLOCKS if holding in b))


def records_of(config: dict, tmp_path, environ=None) -> list[dict]:
    config = {k: v for k, v in config.items() if k not in ("listen", "upstream", "ledger", "routes")}
    config["observe_output"] = {**config.get("observe_output", {}), "sink": str(tmp_path / "observe.jsonl")}
    upstream = Upstream()
    try:
        return run(upstream, tmp_path, environ=environ, **config)[0]
    finally:
        upstream.close()


def test_every_block_of_the_guide_and_the_example_loads():
    assert len(BLOCKS) == 3
    for text in [*BLOCKS, EXAMPLE.read_text(encoding="utf-8")]:
        config = gateway_config_from_dict(tomllib.loads(text))
        assert config.observe is True


def test_the_first_block_writes_one_whole_call_per_model_call_with_its_tags(tmp_path):
    records = records_of(block('preset = "aisdk"'), tmp_path)
    assert [r["type"] for r in records] == ["model_call"] * 3 and all(r["tags"] == {"team": "blue"} for r in records)


def test_the_declared_records_block_gives_the_fields_it_declares(tmp_path):
    records = records_of(block("[[observe_output.records]]"), tmp_path)
    calls = [r for r in records if r["event"] == "model_call"]
    tools = [r["name"] for r in records if r["event"] == "tool"]
    assert len(calls) == 3 and set(calls[0]) == {"event", "team", "model", "usd", "tokens"} and calls[0]["tokens"]["in"] == 1050
    assert tools == ["Read", "Bash", "read_file", "shell", "apply_patch"]


def test_the_aisdlc_block_and_the_example_give_rows_for_the_tables_the_guide_names(tmp_path):
    environ = {"AISDLC_SID": "child-1", "AISDLC_PLAN": "254", "AISDLC_SERVICE": "codex"}
    for i, config in enumerate((block('preset = "aisdlc"'), tomllib.loads(EXAMPLE.read_text(encoding="utf-8")))):
        folder = tmp_path / str(i)
        folder.mkdir()
        records = records_of(config, folder, environ)
        assert {r["table"] for r in records} == {"pl_usage", "pl_spans", "act_tool_calls"}
        assert all(r["sid"] == "child-1" for r in records)
        for table in ("pl_usage", "pl_spans", "act_tool_calls"):
            row = next(r for r in records if r["table"] == table)
            columns = re.search(rf"\| `{table}` \|[^|]*\| (.*?) \|\n", GUIDE).group(1)
            named = re.findall(r"`(\w+)`", re.sub(r"\([^)]*\)", "", columns))  # the values in brackets are not columns
            assert set(named) <= set(row) and len(named) >= 7, table
    assert json.dumps(records).count("codex") >= 5


def test_the_index_and_the_changelog_point_at_the_guide():
    assert "](observe.md)" in (REPO / "docs" / "README.md").read_text(encoding="utf-8")
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "](docs/observe.md)" in changelog
    assert changelog.index("## Bản ghi quan sát") < changelog.index("## Khoá cache theo nhóm"), "the newest entry comes first"
