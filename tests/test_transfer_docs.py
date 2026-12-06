"""The transfer guide and the example configurations work as written: each loads and, on a sample project, writes the folder
the guide describes; the docs index and the changelog point at the guide."""
import re
import tomllib
from pathlib import Path

from test_transfer import project

from aisdk.transfer import load_transfer_config, prepare, transfer_config_from_dict

REPO = Path(__file__).resolve().parents[1]
GUIDE = (REPO / "docs" / "transfer.md").read_text(encoding="utf-8")
EXAMPLES = [REPO / "examples" / "transfer-codex.toml", REPO / "examples" / "transfer-dsh.toml"]


def test_the_guide_s_configuration_writes_what_its_table_says(tmp_path):
    data = tomllib.loads(next(b for b in re.findall(r"```toml\n(.*?)```", GUIDE, re.S) if "[target]" in b))
    data["source"]["path"] = str(project(tmp_path / "proj"))
    result = prepare(transfer_config_from_dict(data), environ={"RUN_DIR": str(tmp_path / "runs")})
    assert result.home == (tmp_path / "runs" / "codex").resolve()
    config = tomllib.loads((result.home / "config.toml").read_text())
    assert list(config["mcp_servers"]) == ["code"] and config["model_providers"]["aisdk"]["env_http_headers"] == {"X-Run-Id": "RUN_ID"}
    assert (result.home / "AGENTS.md").exists() and (result.home / "skills" / "alpha" / "SKILL.md").exists()


def test_each_example_loads_and_writes_for_its_harness(tmp_path):
    for example in EXAMPLES:
        config = load_transfer_config(example)
        assert config.source.path == str(REPO), "a relative path is taken from the file's folder"
        folder = tmp_path / example.stem
        (folder / "proj").mkdir(parents=True)
        project(folder / "proj")
        moved = config.model_copy(update={"source": config.source.model_copy(update={"path": str(folder / "proj")})})
        result = prepare(moved, environ={})
        assert set(result.env) >= {"CODEX_HOME" if config.target.harness == "codex" else "DSH_HOME"}
        assert (result.home / "skills" / "beta" / "SKILL.md").exists()


def test_the_index_and_the_changelog_point_at_the_guide():
    assert "](transfer.md)" in (REPO / "docs" / "README.md").read_text(encoding="utf-8")
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "](docs/transfer.md)" in changelog
    assert changelog.index("## Chuyển bộ đồ nghề") < changelog.index("## Một gateway cho nhiều"), "the newest entry comes first"
