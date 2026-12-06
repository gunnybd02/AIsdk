"""The gateway: a local server that agent harnesses (Claude Code, opencode...) point at instead of the model API. It pins the hosts
that serve a model, marks the prompt cache for the model families that need marks, keeps a ledger of what each call really cost,
and refuses calls once a budget is spent. These are its configuration and the line it writes to the ledger for each call."""
import ipaddress
from typing import Any, Literal, Optional

from pydantic import Field, field_validator, model_validator

from aisdk.contract.messages import Frozen
from aisdk.contract.observe import ObserveOutput

LOOPBACK_NAMES = ("localhost",)


class GatewayRoute(Frozen):
    """Where the calls for some models go. ``match`` is a piece of the model name (``deepseek/``, ``claude``), compared without
    case; the first route that matches decides. ``hosts`` are OpenRouter host tags (``deepinfra/fp8``) in the order to try; with
    ``fallbacks`` false (the default) no host outside the list is used, so the price and the prompt cache stay where you put them."""

    match: str = Field(min_length=1)
    hosts: tuple[str, ...] = Field(min_length=1)
    fallbacks: bool = False
    body: dict[str, Any] = Field(default_factory=dict)
    """Fields added to the request body of this route, where the harness did not set them (objects are merged key by key):
    for example ``{"reasoning": {"effort": "low"}}`` sets a model's reasoning effort for a harness that has no setting for it."""

    @field_validator("hosts")
    @classmethod
    def _no_blank_host(cls, hosts: tuple[str, ...]) -> tuple[str, ...]:
        if any(not h.strip() for h in hosts):
            raise ValueError("a host tag cannot be blank")
        return hosts


class GatewayCacheConfig(Frozen):
    """Prompt cache. ``marks``: ``auto`` adds cache marks to a request that has none when the model's family needs them
    (Claude, per ``core/cache/rules.json``), ``none`` never touches them. ``key`` sends a cache key per session
    (``prompt_cache_key``); on its own it did not keep calls on one host in the experiments, so it is off by default. ``key_scope``
and ``warmup`` are for many sessions that start at once (below)."""

    marks: Literal["auto", "none"] = "auto"
    key: bool = False
    ttl: Literal["5m", "1h"] = "5m"
    key_scope: Literal["session", "group"] = "session"
    """``group``: the sessions of one model, ``group_size`` at a time in the order they come, share one cache key, which
    replaces the harness's own (OpenAI Chat and Responses requests). Sessions that start at once then share the part of the
    prompt they have in common, without putting every session on one key (a key with too many calls a minute overflows)."""
    group_size: int = Field(default=3, ge=1)
    warmup: bool = False
    """The first call of each later session of a group waits (60 seconds at most) until the first call of the group's first
    session is done, so the part they share is in the cache before they ask for it."""


class GatewayConfig(Frozen):
    """The gateway's configuration file. The API key is never here: ``key_env`` names the environment variables to read it from
    (the first that is set wins); when none is set, the caller's own ``Authorization`` header is passed on."""

    listen: str = "127.0.0.1:8787"
    allow_remote: bool = False
    upstream: str = "https://openrouter.ai/api"
    key_env: tuple[str, ...] = ("OPENROUTER_API_KEY", "OPENROUTERKEY1")
    ledger: str = ".aisdk/gateway.jsonl"
    max_usd: Optional[float] = Field(default=None, gt=0)
    max_usd_per_run: Optional[float] = Field(default=None, gt=0)
    """A budget for each run: the calls that name one run in ``run_header`` share it; a run past it is refused while the
    others go on. Calls that name no run count only toward ``max_usd``. A call's cost is known once it ends, so the call
    that crosses the line still runs."""
    run_header: str = Field(default="X-Run-Id", min_length=1)
    timeout_s: float = Field(default=600.0, gt=0)
    routes: tuple[GatewayRoute, ...] = ()
    cache: GatewayCacheConfig = GatewayCacheConfig()
    observe: bool = False  # observe = 1 (or true) writes an observation record for each model call, as observe_output says
    observe_output: ObserveOutput = ObserveOutput()

    @field_validator("upstream")
    @classmethod
    def _http_upstream(cls, upstream: str) -> str:
        if not upstream.startswith(("https://", "http://")):
            raise ValueError("the upstream is an http(s) URL")
        return upstream.rstrip("/")

    @property
    def host(self) -> str:
        return self.listen.rpartition(":")[0].strip("[]")

    @property
    def port(self) -> int:
        return int(self.listen.rpartition(":")[2])

    @model_validator(mode="after")
    def _listen(self) -> "GatewayConfig":
        host, _, port = self.listen.rpartition(":")
        if not host or not port.isdigit() or not 0 <= int(port) <= 65535:
            raise ValueError(f"listen is host:port, not {self.listen!r}")
        name = host.strip("[]")
        try:
            loopback = ipaddress.ip_address(name).is_loopback
        except ValueError:
            loopback = name in LOOPBACK_NAMES
        if not loopback and not self.allow_remote:
            raise ValueError(f"listen on {name} reaches beyond this machine and the gateway has no login; set allow_remote = true "
                             "only on a network you trust")
        return self


class GatewayCall(Frozen):
    """One call that went through the gateway: a line of its ledger. Token counts follow the SDK's usage: ``input_tokens`` is the
    whole prompt, ``cache_read_tokens`` and ``cache_write_tokens`` are parts of it. ``cost_usd`` is what the upstream charged
    (None when it did not say). ``refused`` names why the gateway answered itself without calling upstream (``budget``)."""

    ts: float
    wire: Literal["anthropic", "openai", "responses", "other"]
    path: str
    model: Optional[str] = None
    route: Optional[str] = None
    host: Optional[str] = None
    previous_host: Optional[str] = None
    status: int
    stream: bool = False
    input_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: Optional[float] = None
    ttfb_s: float = 0.0
    seconds: float = 0.0
    marks_added: int = Field(default=0, ge=0)
    refused: Optional[Literal["budget"]] = None
    error: Optional[str] = None  # what the upstream said when it refused the call (4xx/5xx), cut short
    sent_keys: tuple[str, ...] = ()  # the top-level fields of a refused request, to see which one it did not take
    system_hash: Optional[str] = None  # of the request's system prompt: a harness's subagents each have their own
    agent: Optional[str] = None  # a short name for that system prompt (its first words), to group the ledger by agent
    session: Optional[str] = None  # a hash of the conversation the call belongs to (never the id itself), to group by run
    # how a streamed answer ended: its closing event came (complete), the upstream stopped sending before it (upstream_closed),
    # the harness hung up first (harness_closed), or reading from the upstream failed (upstream_error); None when not streamed
    stream_end: Optional[Literal["complete", "upstream_closed", "harness_closed", "upstream_error"]] = None
    last_event: Optional[str] = None  # the type of the last event a streamed answer carried (only its name, never its content)
    answer_id: Optional[str] = None  # the id the upstream gave its answer
    run: Optional[str] = None  # the run the call named in the run header, when runs have their own budget
    tool_calls: tuple[str, ...] = ()  # the names of the tools the model asked for, in order (never their arguments)

    @property
    def host_changed(self) -> bool:
        return self.host is not None and self.previous_host is not None and self.host != self.previous_host

    @property
    def empty_answer(self) -> bool:
        """An answer taken as a success, ended as it should, that carried no token and no cost: in the experiments, a refusal
        of the flex tier under load sent as an empty stream. Nothing is charged for it. A stream cut short is never one: its
        usage may simply not have come."""
        return self.status < 400 and self.refused is None and not self.unfinished and self.input_tokens == 0 \
            and self.output_tokens == 0 and self.cost_usd is None

    @property
    def unfinished(self) -> bool:
        """A streamed answer that did not reach its closing event: its usage, and so its cost, may be missing."""
        return self.stream_end is not None and self.stream_end != "complete"
