"""The package as others get it: one version in the metadata and the code, the data the gateway reads shipped with it, a
gateway image that runs as a plain user with no secret in it, a container configuration that loads, an install check in CI,
and an image pushed only for a version tag."""
import re
import tomllib
from pathlib import Path

import pytest

import aisdk
from aisdk.config_loader import gateway_config_from_dict

REPO = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
DOCKERFILE = (REPO / "docker" / "gateway.Dockerfile").read_text(encoding="utf-8")


def test_one_version_and_the_gateway_s_data_ship_with_the_package():
    assert PYPROJECT["project"]["version"] == aisdk.__version__ == "0.1.0"
    assert "core/cache/*.json" in PYPROJECT["tool"]["setuptools"]["package-data"]["aisdk"]
    assert (REPO / "src" / "aisdk" / "core" / "cache" / "rules.json").is_file()
    assert PYPROJECT["project"]["scripts"]["aisdk"] == "aisdk.cli.main:main"


def test_the_image_runs_the_gateway_as_a_plain_user_and_holds_no_secret():
    instructions = [line.split()[0] for line in DOCKERFILE.splitlines() if line and not line.startswith("#") and line[0].isupper()]
    assert instructions[:2] == ["ARG", "FROM"] and "USER" in instructions
    user = re.search(r"^USER (\S+)$", DOCKERFILE, re.M).group(1)
    assert user not in ("root", "0")
    assert 'ENTRYPOINT ["aisdk", "gateway", "serve", "--config", "/config/gateway.toml"]' in DOCKERFILE
    assert not re.search(r"(KEY|TOKEN|SECRET)\s*=", DOCKERFILE, re.I) and "sk-" not in DOCKERFILE
    ignore = [line.strip() for line in (REPO / "docker" / "gateway.Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
              if line.strip() and not line.startswith("#")]
    assert ignore[0] == "**" and "!src/**" in ignore, "everything is left out first, then only the sources go in"


def test_the_container_configuration_loads_and_keeps_its_key_out():
    text = (REPO / "examples" / "docker" / "gateway.toml").read_text(encoding="utf-8")
    config = gateway_config_from_dict(tomllib.loads(text))
    assert config.listen == "0.0.0.0:8787" and config.allow_remote and config.ledger.startswith("/data/")
    assert config.key_env == ("OPENROUTER_API_KEY",) and "sk-" not in text


def test_ci_installs_the_package_cleanly_and_the_image_is_pushed_only_for_a_version_tag():
    yaml = pytest.importorskip("yaml")
    ci = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    install = "\n".join(step.get("run", "") for step in ci["jobs"]["install"]["steps"])
    assert "pip install ." in install and "-e" not in install.split("pip install")[1].split()[0]
    for command in ("aisdk --version", "aisdk gateway serve --help", "aisdk transfer --help", "rules.json"):
        assert command in install, command
    docker = yaml.safe_load((REPO / ".github" / "workflows" / "docker.yml").read_text(encoding="utf-8"))
    triggers = docker.get("on") or docker.get(True)
    assert triggers["push"] == {"tags": ["v*"]} and "pull_request" in triggers
    assert docker["permissions"] == {"contents": "read", "packages": "write"}
    steps = docker["jobs"]["image"]["steps"]
    build = next(s for s in steps if s.get("uses", "").startswith("docker/build-push-action"))
    assert build["with"]["push"] == "${{ startsWith(github.ref, 'refs/tags/v') }}"
    assert build["with"]["file"] == "docker/gateway.Dockerfile"
    login = next(s for s in steps if s.get("uses", "").startswith("docker/login-action"))
    assert login["if"] == "startsWith(github.ref, 'refs/tags/v')" and login["with"]["password"] == "${{ secrets.GITHUB_TOKEN }}"
