"""The five-minute start works as written: its configuration blocks load, every aisdk command in it is one the CLI knows, the
image it builds is the repository's Dockerfile, and the docs index and the changelog point at it."""
import re
import shlex
import tomllib
from pathlib import Path

from aisdk.cli.main import build_parser
from aisdk.config_loader import gateway_config_from_dict
from aisdk.transfer import transfer_config_from_dict

REPO = Path(__file__).resolve().parents[1]
PAGE = (REPO / "docs" / "quickstart.md").read_text(encoding="utf-8")


def blocks(language: str) -> list[str]:
    return re.findall(rf"```{language}\n(.*?)```", PAGE, re.S)


def test_the_gateway_and_transfer_configurations_load_and_name_one_header():
    gateway_text, transfer_text = blocks("toml")
    gateway = gateway_config_from_dict(tomllib.loads(gateway_text))
    transfer = transfer_config_from_dict(tomllib.loads(transfer_text))
    assert gateway.max_usd_per_run == 0.5 and gateway.routes[0].match == "gpt-6-luna"
    assert gateway.run_header in transfer.gateway.headers, "the run header the transfer sends is the one the budget reads"
    assert transfer.target.harness == "codex" and transfer.gateway.url.endswith(gateway.listen.rpartition(":")[2])


def test_every_aisdk_command_on_the_page_is_one_the_cli_knows():
    parser = build_parser()
    commands = [line for block in blocks("bash") for line in block.splitlines() if line.startswith("aisdk ")]
    assert len(commands) >= 3
    for line in commands:
        parser.parse_args(shlex.split(line)[1:])  # exits on an unknown command or option


def test_the_install_and_the_image_are_the_repository_s():
    commands = " ".join(blocks("bash"))
    assert "/gunnybd02/AIsdk@v0.1.0" in commands and "-f docker/gateway.Dockerfile" in commands
    assert (REPO / "docker" / "gateway.Dockerfile").is_file() and (REPO / "examples" / "docker" / "gateway.toml").is_file()
    assert "-p 127.0.0.1:8787:8787" in commands, "the container's port is opened to this machine only"


def test_the_index_and_the_changelog_point_at_the_page():
    assert "](quickstart.md)" in (REPO / "docs" / "README.md").read_text(encoding="utf-8")
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    state = changelog.split("## Hiện trạng", 1)[1].split("\n## ", 1)[0]
    assert "Bản `0.1.0`" in state and all(word in state for word in ("gateway", "quan sát", "aisdk transfer"))
    assert changelog.index("## Bản 0.1.0") < changelog.index("## Chuyển bộ đồ nghề"), "the newest entry comes first"
