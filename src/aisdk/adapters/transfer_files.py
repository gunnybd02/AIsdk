"""Writing a ``TransferPlan`` into the run's folder: a new temporary folder when none is named, never a folder that already
holds files, never the user's own harness home (``~/.codex``, ``~/.dsh``) or the home folder itself. Skill folders are copied
whole, without following links."""
import shutil
import tempfile
from pathlib import Path
from typing import Optional, Union

from aisdk.contract.errors import ConfigError
from aisdk.contract.transfer import TransferPlan

HOME = "{home}"
OWN_HOMES = (".codex", ".dsh", ".claude", ".agents")  # under the user's home: what a harness keeps for the user


def run_folder(home: Optional[Union[str, Path]], harness: str) -> Path:
    """The folder to write in: ``home`` when it is new or empty and not one the user's harnesses keep, else a refusal; a new
    temporary folder when ``home`` is not given."""
    if home is None:
        return Path(tempfile.mkdtemp(prefix=f"aisdk-{harness}-"))
    folder = Path(home).expanduser().resolve()
    user = Path.home().resolve()
    if folder == user or any(folder == user / own or user / own in folder.parents for own in OWN_HOMES):
        raise ConfigError(f"{folder} is where the user's own harness keeps its settings: name a folder for this run")
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ConfigError(f"{folder} already holds files: name a new or empty folder for this run")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def write_plan(plan: TransferPlan, folder: Path) -> dict[str, str]:
    """Write the plan's files and copy its skill folders into ``folder``; the variables to run with, ``{home}`` filled in."""
    for relative, text in plan.files.items():
        target = folder / relative
        if folder not in target.resolve().parents:
            raise ConfigError(f"a transfer may only write inside its folder, not {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    for source, relative in plan.copies:
        target = folder / relative
        if folder not in target.resolve().parents:
            raise ConfigError(f"a transfer may only copy inside its folder, not {relative}")
        shutil.copytree(source, target, symlinks=True, dirs_exist_ok=False)
    return {name: value.replace(HOME, str(folder)) for name, value in plan.env.items()}
