"""Transfer: give another harness the tool kit of a Claude Code project (skills, MCP servers, instructions), pointed at the
AIsdk gateway, in a folder of its own for one run.

    from aisdk.transfer import load_transfer_config, prepare
    result = prepare(load_transfer_config("transfer.toml"))
    # run the harness with result.env (CODEX_HOME or DSH_HOME points at result.home)

Built-in targets: ``codex`` and ``dsh``. Another package adds a target by registering, under the entry point group
``aisdk.transfer.targets``, a function ``(Toolkit, TransferConfig) -> TransferPlan``: no change to AIsdk is needed.

This is the top of the package, like the CLI: it puts the reader, the writers and the disk together.
"""
import os
import re
import tomllib
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional, Union

from pydantic import ValidationError

from aisdk.adapters.claude_layout import read_claude_project
from aisdk.adapters.transfer_files import run_folder, write_plan
from aisdk.contract.errors import ConfigError
from aisdk.contract.transfer import TransferConfig
from aisdk.core.transfer import WRITERS, Writer, taken

ENTRY_POINT_GROUP = "aisdk.transfer.targets"
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class TransferResult:
    """What a transfer wrote: the run's folder, the variables to run the harness with, the files written and the warnings."""

    home: Path
    env: dict[str, str]
    files: tuple[str, ...]
    warnings: tuple[str, ...]


def targets(entry_points: Optional[Callable[[], Iterable[metadata.EntryPoint]]] = None) -> dict[str, Writer]:
    """Every target harness a transfer can write for: the built-in ones, then those other packages register."""
    found = (entry_points or (lambda: metadata.entry_points(group=ENTRY_POINT_GROUP)))()
    registered = {}
    for entry in found:
        try:
            registered[entry.name] = entry.load()
        except (ImportError, AttributeError, ValueError) as e:  # said when it is asked for, not when another target is used
            registered[entry.name] = _broken(entry.name, e)
    return {**registered, **WRITERS}


def _broken(name: str, error: Exception) -> Writer:
    def refuse(*_: object) -> object:
        """Say why the target cannot be used."""
        raise ConfigError(f"the transfer target {name!r} could not be loaded: {type(error).__name__}: {error}")
    return refuse  # type: ignore[return-value]


def transfer_config_from_dict(data: Mapping[str, object], source: str = "the transfer configuration") -> TransferConfig:
    """A transfer configuration from parsed TOML; a wrong one is a ``ConfigError`` that names the field."""
    try:
        return TransferConfig.model_validate(dict(data))
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors())
        raise ConfigError(f"{source}: {problems}") from e


def load_transfer_config(path: Union[str, Path]) -> TransferConfig:
    """Read a transfer configuration file (TOML). A relative ``source.path`` is taken from the file's folder."""
    file = Path(path)
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except OSError as e:
        raise ConfigError(f"cannot read {file}: {e.strerror or e}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{file} is not valid TOML: {e}") from e
    source = dict(data.get("source") or {})
    if not Path(str(source.get("path", "."))).is_absolute():
        source["path"] = str((file.parent / str(source.get("path", "."))).resolve())
    return transfer_config_from_dict({**data, "source": source}, source=str(file))


def prepare(config: TransferConfig, environ: Optional[Mapping[str, str]] = None,
            entry_points: Optional[Callable[[], Iterable[metadata.EntryPoint]]] = None) -> TransferResult:
    """Read the source's kit, write it for the target harness in the run's folder, and say how to run the harness.

    ``target.home`` may name variables (``${RUN_DIR}/codex``) read from ``environ`` (this process's environment by default)."""
    environ = os.environ if environ is None else environ
    writers = targets(entry_points)
    writer = writers.get(config.target.harness)
    if writer is None:
        raise ConfigError(f"no transfer target {config.target.harness!r}. Available: {', '.join(sorted(writers))}. Another "
                          f"package can add one under the entry point group {ENTRY_POINT_GROUP!r}.")
    kit = taken(read_claude_project(config.source.path), config)
    plan = writer(kit, config)
    home = config.target.home
    folder = run_folder(_VAR.sub(lambda m: environ.get(m.group(1), ""), home) if home else None, config.target.harness)
    env = write_plan(plan, folder)
    if config.gateway.key_env not in env:
        env[config.gateway.key_env] = environ.get(config.gateway.key_env) or "held-by-the-gateway"
    return TransferResult(home=folder, env=env, files=tuple(sorted({*plan.files, *(r for _, r in plan.copies)})),
                          warnings=plan.warnings)
