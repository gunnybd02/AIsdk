"""Rules files and skills: instructions kept outside the code, given to the model in two ways.

* **Rules** are files read into the system prompt at the start: always in force.
* **Skills** are folders with a ``SKILL.md``. The system prompt lists only each skill's name and one-line description. When
  the model decides one fits the task it calls ``load_skill`` to read the whole of it, and ``read_skill_file`` for the
  other files in the folder. So a long skill costs nothing until it is used (progressive disclosure).

A ``SKILL.md`` starts with a block between ``---`` lines holding ``name:`` and ``description:``, then the instructions.

A skill is text somebody else wrote and the model will follow, so it is only as safe as its author: install skills you
trust. What the SDK does guarantee is that ``read_skill_file`` can never leave the skill's folder (no ``..``, no absolute
path, no symlink pointing out) and that sizes are limited.
"""
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence, Union

from aisdk.contract.errors import ConfigError, ToolError
from aisdk.contract.messages import TextPart
from aisdk.core.tools import FunctionTool, function_tool

MAX_RULES_BYTES = 64_000
MAX_SKILL_BYTES = 100_000
SKILL_FILE = "SKILL.md"
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


@dataclass(frozen=True)
class Skill:
    """A skill found on disk: its name, the one line the model sees, its folder, and the instructions (read when asked)."""

    name: str
    description: str
    folder: Path

    def body(self) -> str:
        return parse_skill(self.folder / SKILL_FILE)[2]


def load_rules(paths: Sequence[Union[str, Path]], base: Union[str, Path, None] = None) -> tuple[TextPart, ...]:
    """The rules files as system text, one block each, in the order given. A missing or oversized file is a ``ConfigError``."""
    blocks = []
    for raw in paths:
        path = _resolve(raw, base)
        try:
            data = path.read_bytes()
        except OSError as e:
            raise ConfigError(f"cannot read the rules file {path}: {e.strerror or e}") from None
        if len(data) > MAX_RULES_BYTES:
            raise ConfigError(f"the rules file {path} is {len(data)} bytes; the limit is {MAX_RULES_BYTES}")
        text = data.decode("utf-8", errors="replace").strip()
        if text:
            blocks.append(TextPart(text=f"Rules from {path.name}:\n{text}"))
    return tuple(blocks)


def parse_skill(path: Path) -> tuple[str, str, str]:
    """Read a ``SKILL.md``: ``(name, description, instructions)``. Anything wrong is a ``ConfigError`` naming the file."""
    try:
        data = path.read_bytes()
    except OSError as e:
        raise ConfigError(f"cannot read the skill file {path}: {e.strerror or e}") from None
    if len(data) > MAX_SKILL_BYTES:
        raise ConfigError(f"the skill file {path} is {len(data)} bytes; the limit is {MAX_SKILL_BYTES}")
    lines = data.decode("utf-8", errors="replace").splitlines()
    if not lines or lines[0].strip() != "---":
        raise ConfigError(f"the skill file {path} must start with a '---' block holding name and description")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ConfigError(f"the skill file {path} has no closing '---' after its name and description") from None
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        if ":" in line and line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition(":")
            fields[key.strip().lower()] = value.strip().strip("\"'")
    name, description = fields.get("name", ""), fields.get("description", "")
    if not _NAME.match(name):
        raise ConfigError(f"the skill file {path} has the name {name!r}: use lower-case letters, digits, '-' and '_'")
    if not description:
        raise ConfigError(f"the skill file {path} has no description")
    return name, " ".join(description.split()), "\n".join(lines[end + 1:]).strip()


def discover_skills(folders: Sequence[Union[str, Path]], base: Union[str, Path, None] = None) -> tuple[Skill, ...]:
    """The skills in the given folders. A folder that holds a ``SKILL.md`` is one skill; else each sub-folder that does is.

    Sorted by name. Two skills with one name are a ``ConfigError``: the model must not guess which one is meant.
    """
    found: dict[str, Skill] = {}
    for raw in folders:
        root = _resolve(raw, base)
        if not root.is_dir():
            raise ConfigError(f"the skills folder {root} does not exist")
        candidates = [root] if (root / SKILL_FILE).is_file() else sorted(p for p in root.iterdir() if (p / SKILL_FILE).is_file())
        for folder in candidates:
            name, description, _ = parse_skill(folder / SKILL_FILE)
            if name in found:
                raise ConfigError(f"two skills are named {name!r}: {found[name].folder} and {folder}")
            found[name] = Skill(name, description, folder)
    return tuple(found[n] for n in sorted(found))


def skills_system(skills: Sequence[Skill]) -> Optional[TextPart]:
    """The system text that lists the skills: name and description only. None when there are none."""
    if not skills:
        return None
    lines = "\n".join(f"- {s.name}: {s.description}" for s in skills)
    return TextPart(text="Skills you can load when a task fits one. Call load_skill with the name to read it:\n" + lines)


def skill_tools(skills: Sequence[Skill]) -> list[FunctionTool]:
    """The tools ``load_skill`` and ``read_skill_file``. Empty when there are no skills."""
    if not skills:
        return []
    by_name = {s.name: s for s in skills}

    def find(name: str) -> Skill:
        if name not in by_name:
            raise ToolError(f"there is no skill named {name!r}; the skills are: {', '.join(sorted(by_name))}")
        return by_name[name]

    @function_tool
    def load_skill(name: str) -> str:
        """Read the instructions of a skill. Use it when the task fits the skill's description."""
        skill = find(name)
        files = sorted(p.relative_to(skill.folder).as_posix() for p in skill.folder.rglob("*")
                       if p.is_file() and p.name != SKILL_FILE and not p.is_symlink())[:50]
        extra = ("\n\nOther files in this skill (read with read_skill_file): " + ", ".join(files)) if files else ""
        return f"Skill {skill.name}:\n{skill.body()}{extra}"

    @function_tool
    def read_skill_file(name: str, path: str) -> str:
        """Read a file of a skill by its path inside the skill's folder."""
        skill = find(name)
        target = _inside(skill.folder, path)
        try:
            data = target.read_bytes()
        except OSError:
            raise ToolError(f"read_skill_file: there is no file {path!r} in the skill {name!r}") from None
        if len(data) > MAX_SKILL_BYTES:
            raise ToolError(f"read_skill_file: {path!r} is {len(data)} bytes; the limit is {MAX_SKILL_BYTES}")
        if b"\x00" in data:
            raise ToolError(f"read_skill_file: {path!r} is not a text file")
        return data.decode("utf-8", errors="replace")

    return [load_skill, read_skill_file]


def _inside(folder: Path, relative: str) -> Path:
    """The file at ``relative`` in ``folder``, or ``ToolError`` if it would be outside it (also through a symlink)."""
    if not relative or "\x00" in relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ToolError(f"read_skill_file: the path {relative!r} is not allowed; give a path inside the skill's folder")
    root = folder.resolve()
    target = (root / relative).resolve()
    if root != target and root not in target.parents:
        raise ToolError(f"read_skill_file: the path {relative!r} is not allowed; give a path inside the skill's folder")
    return target


def _resolve(raw: Union[str, Path], base: Union[str, Path, None]) -> Path:
    path = Path(raw).expanduser()
    return path if path.is_absolute() or base is None else Path(base) / path
