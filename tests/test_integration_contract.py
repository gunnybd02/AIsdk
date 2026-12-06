"""The data other tools read hold to their published schemas: aisdk transfer --json, every kind of aisdk gateway report --json
row, and the records of the aisdk and aisdlc observation presets are checked against docs/schemas/*.v1.json (every required
field, no field the schema does not name). A field added, removed or renamed without the schema changing turns these red."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_gateway_observe import Upstream, run
from test_transfer_cli import project, transfer, write_config

from aisdk.cli.gateway import REPORT_SCHEMA
from aisdk.cli.transfer import RESULT_SCHEMA
from aisdk.contract import GatewayCall
from aisdk.core.output import validate

REPO = Path(__file__).resolve().parents[1]
SCHEMAS = REPO / "docs" / "schemas"
SRC = REPO / "src"


def schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def fits(value: object, name: str) -> list[str]:
    return validate(value, schema(name))


def test_the_transfer_result_fits_its_schema(tmp_path):
    project(tmp_path / "proj")
    done = transfer("--config", str(write_config(tmp_path)), "--json")
    result = json.loads(done.stdout)
    assert result["schema"] == RESULT_SCHEMA == 1 and fits(result, "transfer-result.v1.json") == []
    assert fits({k: v for k, v in result.items() if k != "warnings"}, "transfer-result.v1.json"), "a field gone is caught"
    assert fits({**result, "extra": 1}, "transfer-result.v1.json"), "a field added is caught"


def ledger_file(path: Path) -> Path:
    calls = [GatewayCall(ts=1.0, wire="openai", path="/v1/chat/completions", status=200, model="deepseek/x", host="DeepInfra",
                         input_tokens=100, cache_read_tokens=80, output_tokens=5, cost_usd=0.001, session="s1", agent="You are"),
             GatewayCall(ts=2.0, wire="responses", path="/v1/responses", status=200, model="openai/luna", host="tier:flex",
                         stream=True, stream_end="complete", session="s2", system_hash="h", agent="You are Codex"),
             GatewayCall(ts=3.0, wire="openai", path="/v1/chat/completions", status=402, refused="budget", model="deepseek/x")]
    path.write_text("".join(c.model_dump_json() + "\n" for c in calls))
    return path


@pytest.mark.parametrize("by", [None, "agent", "session"])
def test_every_kind_of_report_row_fits_its_schema(tmp_path, by):
    ledger = ledger_file(tmp_path / "ledger.jsonl")
    done = subprocess.run([sys.executable, "-m", "aisdk", "gateway", "report", "--ledger", str(ledger), "--json",
                           *(["--by", by] if by else [])], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"})
    rows = json.loads(done.stdout)
    assert rows and all(row["schema"] == REPORT_SCHEMA == 1 for row in rows)
    assert [fits(row, "report-row.v1.json") for row in rows] == [[] for _ in rows]
    definition = schema("report-row.v1.json")["$defs"][by or "host"]
    assert set(rows[0]) == set(definition["properties"]), "each row has exactly the fields of its own kind"


@pytest.mark.parametrize("preset", ["aisdk", "aisdlc"])
def test_every_observation_record_of_a_preset_fits_its_schema(tmp_path, preset):
    upstream = Upstream()
    try:
        records, _ = run(upstream, tmp_path, observe=1, environ={"SID": "child-1"},
                         observe_output={"sink": str(tmp_path / "observe.jsonl"), "preset": preset, "tags": {"sid": "${SID}"}})
    finally:
        upstream.close()
    assert records and [fits(r, f"observe-{preset}.v1.json") for r in records] == [[] for _ in records]
    if preset == "aisdlc":
        assert {r["table"] for r in records} == {"pl_usage", "pl_spans", "act_tool_calls"}


def test_the_call_in_the_aisdk_schema_is_the_ledger_line_as_the_code_has_it():
    published = schema("observe-aisdk.v1.json")["$defs"]["GatewayCall"]
    current = GatewayCall.model_json_schema()
    current.pop("title", None)
    assert published == current, "GatewayCall changed: update docs/schemas/observe-aisdk.v1.json (a new version if not an addition)"


def test_each_schema_names_itself_and_the_contract_page_lists_them_all():
    page = (REPO / "docs" / "contracts.md").read_text(encoding="utf-8")
    for path in sorted(SCHEMAS.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["$id"].endswith("/" + path.name) and ".v1." in path.name
        assert f"](schemas/{path.name})" in page, path.name
