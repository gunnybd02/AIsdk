"""Structured output from a configuration file and the command line: [output] written in the file, from a schema file, or a
pydantic model; --output-schema and --output-mode; the JSON printed; exit code 5; and the example, offline."""
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from aisdk.config_loader import build_agent, config_from_dict, output_spec
from aisdk.contract import OutputConfig
from aisdk.contract.errors import ConfigError

REPO = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(REPO / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
SCHEMA = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer", "minimum": 1}}}


def cli(*args, cwd):
    return subprocess.run([sys.executable, "-m", "aisdk", "run", *args], capture_output=True, text=True, env=ENV, cwd=cwd, timeout=60)


def test_output_from_the_file_from_a_schema_file_and_from_a_model(tmp_path, monkeypatch):
    assert output_spec(OutputConfig(json_schema=SCHEMA)).check({"n": 2}) == ({"n": 2}, [])
    (tmp_path / "s.json").write_text(json.dumps(SCHEMA))
    assert output_spec(OutputConfig(schema_file="s.json"), base=tmp_path).check({"n": 0})[1]
    (tmp_path / "shapes.py").write_text("from pydantic import BaseModel\nclass Pair(BaseModel):\n    a: int\n    b: int\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    spec = output_spec(OutputConfig(model="shapes:Pair", mode="prompted"))
    assert spec.mode == "prompted" and spec.check({"a": "1", "b": 2}) == ({"a": 1, "b": 2}, [])


@pytest.mark.parametrize("config,error", [
    (OutputConfig(schema_file="missing.json"), "cannot read it"),
    (OutputConfig(model="no_such_module_xyz:Thing"), "cannot import"),
    (OutputConfig(model="json:NoSuchThing"), "has no NoSuchThing"),
    (OutputConfig(json_schema={"type": "object", "if": {}}), "cannot be checked"),
])
def test_a_wrong_output_setting_is_a_config_error(tmp_path, config, error):
    with pytest.raises(ConfigError, match=error):
        output_spec(config, base=tmp_path)


def test_a_bad_schema_file_is_a_config_error(tmp_path):
    (tmp_path / "bad.json").write_text("{not json")
    with pytest.raises(ConfigError, match="not valid JSON"):
        output_spec(OutputConfig(schema_file="bad.json"), base=tmp_path)


def test_the_agent_built_from_a_configuration_gives_its_output():
    config = config_from_dict({"model": "echo/demo", "output": {"json_schema": SCHEMA}})
    result = build_agent(config).run_sync('{"n": 4}')
    assert result.stop == "completed" and result.output == {"n": 4}


def test_the_cli_prints_the_output_as_json_and_exits_0(tmp_path):
    (tmp_path / "s.json").write_text(json.dumps(SCHEMA))
    done = cli('{"n": 3}', "--model", "echo/demo", "--output-schema", "s.json", cwd=tmp_path)
    assert done.returncode == 0, done.stderr and json.loads(done.stdout) == {"n": 3}
    assert json.loads(done.stdout) == {"n": 3}


def test_the_cli_exits_5_when_the_answer_never_fits(tmp_path):
    (tmp_path / "s.json").write_text(json.dumps(SCHEMA))
    done = cli('{"n": 0}', "--model", "echo/demo", "--output-schema", "s.json", "--output-mode", "prompted", cwd=tmp_path)
    assert done.returncode == 5 and "did not fit the output schema after 3 tries" in done.stderr


def test_output_mode_without_a_schema_is_an_error(tmp_path):
    done = cli("hi", "--model", "echo/demo", "--output-mode", "native", cwd=tmp_path)
    assert done.returncode == 1 and "--output-mode needs an output schema" in done.stderr


def test_output_from_the_configuration_file_and_the_mode_flag_over_it(tmp_path):
    (tmp_path / "aisdk.toml").write_text('model = "echo/demo"\n[output]\nmode = "tool"\njson_schema = { type = "object", '
                                         'required = ["n"], properties = { n = { type = "integer" } } }\n')
    done = cli('{"n": 9}', "--output-mode", "prompted", cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"n": 9}


def test_the_example_runs_offline_and_fixes_its_answer(capsys):
    invoice = runpy.run_path(str(REPO / "examples" / "structured.py"))["main"]()
    out = capsys.readouterr().out
    assert invoice.currency == "VND" and invoice.total == 590000 and len(invoice.lines) == 2
    assert "answer 1 sent back:" in out and "$.currency" in out and "$.total" in out and "accepted after 1 fix(es)" in out
