"""Transfer: a harness's tool kit (skills, MCP servers, instructions) written out for another harness, pointed at the AIsdk
gateway, in a folder of its own for one run. The configuration says where the kit comes from, which harness it goes to and
what to take; the kit, read from disk, is a ``Toolkit``; what a target harness needs written is a ``TransferPlan``.

Nothing secret is copied: a server's variable whose value names another variable, or whose name looks secret, is passed by
name, and the run's environment gives its value."""
from typing import Literal, Optional

from pydantic import Field, field_validator

from aisdk.contract.messages import Frozen


class TransferSource(Frozen):
    """Where the kit comes from. ``claude-code``: a project laid out for Claude Code (``.mcp.json``, ``.claude/skills``,
    ``CLAUDE.md``) at ``path``."""

    kind: Literal["claude-code"] = "claude-code"
    path: str = "."


class TransferTarget(Frozen):
    """The harness the kit goes to (``codex``, ``dsh``, or a name a plugin registers), the folder it is written to (a new
    temporary folder when not given; never an existing folder that holds files), and the model it runs."""

    harness: str = Field(min_length=1)
    home: Optional[str] = None
    model: str = Field(min_length=1)
    effort: Optional[str] = None
    sandbox: str = "workspace-write"
    approval: str = "never"
    network: bool = True  # inside the sandbox: a project's tests may start servers on 127.0.0.1


class TransferInclude(Frozen):
    """What to take: skill and MCP server names (``*`` for all), and whether the instructions (``CLAUDE.md``) go along."""

    skills: tuple[str, ...] = ("*",)
    mcp: tuple[str, ...] = ("*",)
    instructions: bool = True


class TransferGateway(Frozen):
    """The AIsdk gateway the harness calls. ``headers`` go on every call (a value ``${NAME}`` is read from the run's
    environment); ``key_env`` is the variable the harness reads its key from: the gateway holds the real key."""

    url: str = "http://127.0.0.1:8787"
    headers: dict[str, str] = {}
    key_env: str = "AISDK_GATEWAY_KEY"
    stream_retries: int = Field(default=20, ge=0)

    @field_validator("url")
    @classmethod
    def _http(cls, url: str) -> str:
        if not url.startswith(("http://", "https://")):
            raise ValueError("the gateway url is an http(s) URL")
        return url.rstrip("/")


class TransferConfig(Frozen):
    """One transfer: from a source to a target harness, taking what ``include`` names, pointed at ``gateway``."""

    source: TransferSource = TransferSource()
    target: TransferTarget
    include: TransferInclude = TransferInclude()
    gateway: TransferGateway = TransferGateway()


class KitSkill(Frozen):
    """A skill of the kit: its name and its folder (the one holding ``SKILL.md``)."""

    name: str
    folder: str


class KitServer(Frozen):
    """An MCP server of the kit. ``env`` and ``headers`` hold only values safe to copy; ``env_from`` names the variables the
    run's environment must give; ``bearer_env`` names the variable holding an HTTP server's bearer token."""

    name: str
    transport: Literal["stdio", "http"] = "stdio"
    command: Optional[str] = None
    args: tuple[str, ...] = ()
    env: dict[str, str] = {}
    env_from: tuple[str, ...] = ()
    url: Optional[str] = None
    headers: dict[str, str] = {}
    bearer_env: Optional[str] = None


class Toolkit(Frozen):
    """A harness's kit, read from its own layout: skills, MCP servers, instructions, and what reading it had to leave out."""

    skills: tuple[KitSkill, ...] = ()
    servers: tuple[KitServer, ...] = ()
    instructions: str = ""
    warnings: tuple[str, ...] = ()


class TransferPlan(Frozen):
    """What a target needs written in its folder: ``files`` (path in the folder -> text), ``copies`` (a skill folder -> its
    path in the folder), the variables the harness must run with (``env``; ``{home}`` stands for the folder), and warnings."""

    files: dict[str, str] = {}
    copies: tuple[tuple[str, str], ...] = ()
    env: dict[str, str] = {}
    warnings: tuple[str, ...] = ()
