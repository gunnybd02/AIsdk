"""``aisdk transfer``: one command writes the run's folder from a configuration file and says how to run the harness; a real
key already in the environment is never printed; a wrong configuration exits with 2 and says why."""
import json
import os
import subprocess
import sys
from pathlib import Path

from test_transfer import project

SRC = Path(__file__).resolve().parents[1] / "src"


def transfer(*args: str, env_extra: dict = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1", **(env_extra or {})}
    env.pop("AISDK_GATEWAY_KEY", None)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-m", "aisdk", "transfer", *args], capture_output=True, text=True, timeout=60, env=env)


def write_config(folder: Path, harness: str = "codex") -> Path:
    path = folder / "transfer.toml"
    path.write_text(f'[source]\npath = "proj"\n\n[target]\nharness = "{harness}"\nmodel = "openai/gpt-6-luna"\n\n'
                    '[gateway]\nheaders = {{ X-Run-Id = "${{RUN_ID}}" }}\n'.replace("{{", "{").replace("}}", "}"))
    return path


def test_the_command_writes_the_folder_and_prints_how_to_run_the_harness(tmp_path):
    project(tmp_path / "proj")
    done = transfer("--config", str(write_config(tmp_path)), "--home", str(tmp_path / "run"))
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert lines[0] == f"codex: written to {tmp_path / 'run'}" and f"  export CODEX_HOME={tmp_path / 'run'}" in lines
    assert "  export AISDK_GATEWAY_KEY=held-by-the-gateway" in lines
    assert any(line.startswith("warning: server 'code': API_TOKEN looks secret") for line in lines)
    assert (tmp_path / "run" / "config.toml").exists()


def test_json_output_and_a_real_key_is_never_printed(tmp_path):
    project(tmp_path / "proj")
    done = transfer("--config", str(write_config(tmp_path, "dsh")), "--json", env_extra={"AISDK_GATEWAY_KEY": "sk-real-key-0001"})
    assert done.returncode == 0, done.stderr
    data = json.loads(done.stdout)
    assert data["harness"] == "dsh" and set(data["env"]) == {"DSH_HOME"} and Path(data["home"]).is_dir()
    assert "skills/alpha" in data["files"] and data["warnings"]
    assert "sk-real-key-0001" not in done.stdout + done.stderr


def test_a_wrong_configuration_exits_with_2_and_says_why(tmp_path):
    bad = tmp_path / "transfer.toml"
    bad.write_text('[target]\nharness = "codex"\n')
    done = transfer("--config", str(bad))
    assert done.returncode == 2 and "target.model" in done.stderr
    missing = transfer("--config", str(tmp_path / "nope.toml"))
    assert missing.returncode == 2 and "cannot read" in missing.stderr
