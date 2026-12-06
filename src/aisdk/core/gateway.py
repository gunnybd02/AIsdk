"""The gateway's decisions, with no network and no files: which route a model takes, how a request body is changed on its way
upstream, where cache marks go, what an answer says about its host, tokens and cost, whether the budget is spent, and a summary of
the ledger. The server in ``aisdk.gateway`` does the I/O around these.

Three wire formats are changed: Anthropic's Messages (``/v1/messages``, what Claude Code speaks), OpenAI's Chat Completions
(``/v1/chat/completions``, what opencode, the DeepSeek harness and most tools speak) and OpenAI's Responses (``/v1/responses``, what
Codex speaks). Other paths go through unchanged.
"""
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Literal, Mapping, Optional

from aisdk.contract.gateway import GatewayCacheConfig, GatewayCall, GatewayRoute
from aisdk.core import observe
from aisdk.core.cache.capabilities import CacheRules

Wire = Literal["anthropic", "openai", "responses", "other"]
SESSION_HEADERS = ("x-aisdk-session", "x-session-id", "x-claude-code-session-id", "session_id", "conversation_id")
_UNMARKABLE = {"thinking", "redacted_thinking"}


def wire_of(path: str) -> Wire:
    bare = path.split("?", 1)[0].rstrip("/")
    if bare.endswith("/v1/messages"):
        return "anthropic"
    if bare.endswith("/v1/chat/completions"):
        return "openai"
    if bare.endswith("/v1/responses"):
        return "responses"
    return "other"


def route_for(model: Optional[str], routes: Iterable[GatewayRoute]) -> Optional[GatewayRoute]:
    """The first route whose ``match`` is in the model name (case ignored)."""
    if not model:
        return None
    lowered = model.lower()
    return next((r for r in routes if r.match.lower() in lowered), None)


def provider_object(route: GatewayRoute, existing: Optional[Mapping[str, Any]] = None) -> dict:
    """OpenRouter's ``provider`` preferences for a route: try the hosts in order and, unless the route allows fallbacks, use no
    other host."""
    out = {**(existing or {}), "order": list(route.hosts), "allow_fallbacks": route.fallbacks}
    if not route.fallbacks:
        out["only"] = list(route.hosts)
    return out


def session_of(body: Mapping[str, Any], headers: Mapping[str, str]) -> Optional[str]:
    """A name for the conversation a call belongs to: a session header if the harness sends one (Codex sends ``session_id``),
    else the request's own user field (Anthropic ``metadata.user_id``, OpenAI ``user``), else its ``prompt_cache_key``."""
    lowered = {k.lower(): v for k, v in headers.items()}
    for name in SESSION_HEADERS:
        if lowered.get(name):
            return str(lowered[name])[:200]
    metadata = body.get("metadata")
    user = (metadata.get("user_id") if isinstance(metadata, Mapping) else None) or body.get("user") or body.get("prompt_cache_key")
    return str(user)[:200] if user else None


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) for b in content if isinstance(b, Mapping))
    return ""


def system_text(body: Mapping[str, Any], wire: Wire) -> str:
    """The system prompt of a request: Anthropic's ``system``; OpenAI Chat's system and developer messages; for Responses, its
    ``instructions`` and the system and developer items of its ``input``."""
    if wire == "anthropic":
        return _text_of(body.get("system"))
    if wire == "responses":
        items = body.get("input") if isinstance(body.get("input"), list) else []
        parts = [_text_of(body.get("instructions"))] + [_text_of(i.get("content")) for i in items
                                                         if isinstance(i, Mapping) and i.get("role") in ("system", "developer")]
        return "\n".join(part for part in parts if part)
    messages = body.get("messages") or []
    return "\n".join(_text_of(m.get("content")) for m in messages
                     if isinstance(m, Mapping) and m.get("role") in ("system", "developer"))


AGENT_LABEL_CHARS = 60
_HEADER_LINE = re.compile(r"^x-[A-Za-z0-9-]+:")


def agent_of(body: Mapping[str, Any], wire: Wire) -> tuple[Optional[str], Optional[str]]:
    """Which agent of a harness made a call: a hash of its system prompt and a short label (the prompt's first line). A harness's
    subagents each have their own system prompt, so the ledger can be summed up by agent."""
    text = system_text(body, wire).strip()
    if not text:
        return None, None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # a harness may put a header line first (Claude Code: "x-anthropic-billing-header: ..."): name the agent by its first words
    first = next((line for line in lines if not _HEADER_LINE.match(line)), lines[0] if lines else "")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], _clip(first)


def _clip(line: str) -> str:
    return line if len(line) <= AGENT_LABEL_CHARS else line[:AGENT_LABEL_CHARS - 1] + "…"


class AgentNamer:
    """Names the agents of a harness as their calls come in. Agents of one harness often share the start of their system prompt
    (Claude Code's main agent and its subagents all begin the same way), so an agent seen for the first time is named by the
    first line of its prompt that no agent before it had: for a subagent, the first words of its own instructions."""

    def __init__(self) -> None:
        self._seen: set[str] = set()
        self._labels: dict[str, str] = {}

    def name(self, body: Mapping[str, Any], wire: Wire) -> tuple[Optional[str], Optional[str]]:
        digest, first = agent_of(body, wire)
        if digest is None:
            return None, None
        if digest not in self._labels:
            lines = [line.strip() for line in system_text(body, wire).splitlines()
                     if line.strip() and not _HEADER_LINE.match(line.strip())]
            own = next((line for line in lines if line not in self._seen), None)
            self._labels[digest] = _clip(own) if own else first or ""
            self._seen.update(lines)
        return digest, self._labels[digest]


# ---------------------------------------------------------------- cache marks


def has_marks(body: Mapping[str, Any]) -> bool:
    """Whether the request already carries a cache mark anywhere."""
    return '"cache_control"' in json.dumps(body, ensure_ascii=False)


def _mark(ttl: Optional[str]) -> dict:
    return {"type": "ephemeral", **({"ttl": ttl} if ttl else {})}


def _mark_content(content: Any, mark: dict) -> tuple[Any, bool]:
    """The content with its last markable block marked; a string becomes one text block."""
    if isinstance(content, str):
        return ([{"type": "text", "text": content, "cache_control": mark}], True) if content else (content, False)
    if isinstance(content, list):
        for index in range(len(content) - 1, -1, -1):
            block = content[index]
            if isinstance(block, Mapping) and block.get("type") not in _UNMARKABLE:
                if block.get("type") == "text" and not block.get("text"):
                    continue
                return [*content[:index], {**block, "cache_control": mark}, *content[index + 1:]], True
    return content, False


def add_marks(body: Mapping[str, Any], wire: Wire, most: int, ttl: Optional[str] = None) -> tuple[dict, int]:
    """Mark the end of the system prompt and of the last two messages, up to ``most`` marks: the next call's prefix then ends
    on a mark this call wrote."""
    out, added, mark = dict(body), 0, _mark(ttl)
    messages = list(body.get("messages") or [])
    if wire == "anthropic" and body.get("system") and added < most:
        out["system"], done = _mark_content(body["system"], mark)
        added += done
    if wire == "openai":
        for index, message in enumerate(messages):
            if isinstance(message, Mapping) and message.get("role") in ("system", "developer") and added < most:
                content, done = _mark_content(message.get("content"), mark)
                if done:
                    messages[index], added = {**message, "content": content}, added + 1
                break
    for index in range(len(messages) - 1, max(len(messages) - 3, -1), -1):
        message = messages[index]
        if added >= most or not isinstance(message, Mapping) or message.get("role") in ("system", "developer"):
            continue
        content, done = _mark_content(message.get("content"), mark)
        if done:
            messages[index], added = {**message, "content": content}, added + 1
    if messages:
        out["messages"] = messages
    return out, added


def add_missing(body: Mapping[str, Any], extra: Mapping[str, Any]) -> dict:
    """``body`` with the fields of ``extra`` it does not have; where both hold an object, the same inside it."""
    out = dict(body)
    for key, value in extra.items():
        if key not in out:
            out[key] = value
        elif isinstance(out[key], Mapping) and isinstance(value, Mapping):
            out[key] = add_missing(out[key], value)
    return out


def rewrite(body: Mapping[str, Any], wire: Wire, route: Optional[GatewayRoute], cache: GatewayCacheConfig, rules: CacheRules,
            session: Optional[str] = None, group_key: Optional[str] = None) -> tuple[dict, int]:
    """The body to send upstream and how many cache marks were added. Anthropic, OpenAI Chat and Responses bodies change: the
    route's hosts and extra fields, and the cache key when asked (a Responses request that names its own key keeps it, except for a ``group_key``, which goes on
    every OpenAI Chat and Responses request). Marks are
    added only to Anthropic and Chat bodies, when the model's family needs them and the request has none: Responses models cache
    on their own."""
    if wire not in ("anthropic", "openai", "responses"):
        return dict(body), 0
    out = dict(body)
    if route is not None:
        out["provider"] = provider_object(route, body.get("provider") if isinstance(body.get("provider"), Mapping) else None)
        out = add_missing(out, route.body)
    if group_key and wire in ("openai", "responses"):
        out["prompt_cache_key"] = group_key
    elif cache.key and session and not (wire == "responses" and body.get("prompt_cache_key")):
        out["prompt_cache_key"] = session
    if wire == "responses":
        return out, 0
    added = 0
    model = body.get("model")
    if cache.marks == "auto" and isinstance(model, str) and not has_marks(body):
        rule = rules.for_model(f"openrouter/{model}")
        if rule is not None and rule.kind == "breakpoints":
            ttl = "1h" if cache.ttl == "1h" and "1h" in rule.ttls else None
            out, added = add_marks(out, wire, rule.max_breakpoints, ttl)
    return out, added


# ---------------------------------------------------------------- reading answers


@dataclass
class Observed:
    """What an answer said about itself. ``input_tokens`` is the whole prompt; the cache counts are parts of it."""

    host: Optional[str] = None
    model: Optional[str] = None
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Optional[float] = None
    answer_id: Optional[str] = field(default=None, compare=False)  # not usage: left out when two readings are compared
    tools: dict[str, str] = field(default_factory=dict, compare=False)  # call id -> a tool the model asked for, in order

    def take_marks(self, wire: str, data: Mapping[str, object]) -> None:
        """The answer's id and the tools it asks for, from a whole answer or one event (``core.observe.marks``)."""
        ident, tools = observe.marks(wire, data)
        self.answer_id = self.answer_id or ident
        self.tools.update((key, name) for key, name in tools if key not in self.tools)

    def take_anthropic_usage(self, usage: Mapping[str, Any]) -> None:
        fresh = int(usage.get("input_tokens") or 0)
        self.cache_read_tokens = int(usage.get("cache_read_input_tokens") or 0)
        self.cache_write_tokens = int(usage.get("cache_creation_input_tokens") or 0)
        self.input_tokens = fresh + self.cache_read_tokens + self.cache_write_tokens
        self.output_tokens = int(usage.get("output_tokens") or 0)
        self._take_cost(usage)

    def take_openai_usage(self, usage: Mapping[str, Any]) -> None:
        details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
        self.input_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        self.cache_read_tokens = int(details.get("cached_tokens") or 0)
        self.cache_write_tokens = int(details.get("cache_write_tokens") or 0)
        self.output_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        self._take_cost(usage)

    def _take_cost(self, usage: Mapping[str, Any]) -> None:
        if usage.get("cost") is not None:
            self.cost_usd = float(usage["cost"])


_CLOSING = {"message_stop", "response.completed", "response.failed", "response.incomplete", "error"}


def _tier(answer: Mapping[str, object]) -> Optional[str]:
    """Where a Responses answer was served when it names no host: OpenRouter's Responses API leaves ``provider`` out but says the
    ``service_tier`` (``flex``, ``default``...), which for OpenAI's models is what the pinned host decides."""
    tier = answer.get("service_tier")
    return f"tier:{tier}" if isinstance(tier, str) and tier else None


@dataclass
class AnswerReader:
    """Reads an answer as it passes: line by line for a stream, whole for a body. For a stream it also keeps the type of the
    last named event (``[DONE]`` only when nothing came before it) and whether the closing event came: Anthropic's
    ``message_stop``, Chat's ``[DONE]`` or a finish reason, a Responses ``response.completed``, ``response.failed`` or
    ``response.incomplete``, or an ``error`` event."""

    wire: Wire
    seen: Observed = field(default_factory=Observed)
    last_event: Optional[str] = None
    finished: bool = False

    def line(self, raw: bytes) -> None:
        text = raw.decode("utf-8", "replace").strip()
        if not text.startswith("data:"):
            return
        payload = text[5:].strip()
        if payload == "[DONE]":
            self.last_event, self.finished = self.last_event or "[DONE]", True  # keep the named event before it
            return
        if not payload:
            return
        try:
            event = json.loads(payload)
        except json.JSONDecodeError:
            return
        if isinstance(event, dict):
            self._mark(event)
            self._event(event)

    def _mark(self, event: dict) -> None:
        kind = event.get("type") or event.get("object")
        self.last_event = str(kind)[:60] if kind else self.last_event
        choices = event.get("choices") if isinstance(event.get("choices"), list) else []
        if kind in _CLOSING or any(isinstance(c, Mapping) and c.get("finish_reason") for c in choices):
            self.finished = True

    def body(self, raw: bytes) -> None:
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(data, dict):
            return
        self.seen.host = data.get("provider") or _tier(data) or self.seen.host
        self.seen.model = data.get("model") or self.seen.model
        self.seen.take_marks(self.wire, data)
        usage = data.get("usage")
        if isinstance(usage, Mapping):
            (self.seen.take_anthropic_usage if self.wire == "anthropic" else self.seen.take_openai_usage)(usage)

    def _event(self, event: dict) -> None:
        seen = self.seen
        seen.take_marks(self.wire, event)
        if self.wire == "anthropic":
            if event.get("type") == "message_start":
                message = event.get("message") or {}
                seen.host = message.get("provider") or seen.host
                seen.model = message.get("model") or seen.model
            elif event.get("type") == "message_delta" and isinstance(event.get("usage"), Mapping):
                seen.take_anthropic_usage(event["usage"])
            return
        inner = event.get("response") if isinstance(event.get("response"), Mapping) else event  # Responses wraps the answer
        seen.host = inner.get("provider") or event.get("provider") or _tier(inner) or seen.host
        seen.model = inner.get("model") or seen.model
        if isinstance(inner.get("usage"), Mapping):
            seen.take_openai_usage(inner["usage"])


# ---------------------------------------------------------------- budget, hosts, ledger


def spent(calls: Iterable[GatewayCall]) -> float:
    return sum(c.cost_usd or 0.0 for c in calls)


def over_budget(spent_usd: float, max_usd: Optional[float]) -> bool:
    return max_usd is not None and spent_usd >= max_usd


BUDGET_STATUS = 402  # not 429 or 5xx, which harnesses retry: the run should stop and say why


def spent_by_run(calls: Iterable[GatewayCall]) -> dict[str, float]:
    """The known cost of each run the calls named."""
    spent: dict[str, float] = {}
    for call in calls:
        if call.run:
            spent[call.run] = spent.get(call.run, 0.0) + (call.cost_usd or 0.0)
    return spent


def refusal(wire: Wire, spent_usd: float, max_usd: float, run: Optional[str] = None) -> tuple[int, bytes]:
    """The error a harness shows when the budget is spent (the gateway's, or one run's), in the format of its own API."""
    if run is not None:
        message = (f"aisdk gateway: the budget of ${max_usd:.2f} for the run {run!r} is spent (${spent_usd:.4f} so far); "
                   "raise max_usd_per_run in the gateway configuration or start a new run")
    else:
        message = (f"aisdk gateway: the budget of ${max_usd:.2f} is spent (${spent_usd:.4f} so far); raise max_usd in the "
                   "gateway configuration or start a new ledger")
    if wire == "anthropic":
        body = {"type": "error", "error": {"type": "budget_exceeded", "message": message}}
    else:
        body = {"error": {"message": message, "type": "budget_exceeded", "code": "budget_exceeded"}}
    return BUDGET_STATUS, json.dumps(body).encode()


class HostTracker:
    """The host that last answered each conversation (by session, else by model), to see a change of host: the prompt cache
    lives on one host, so a change usually means the call paid full price."""

    def __init__(self) -> None:
        self._last: dict[str, str] = {}

    def see(self, key: Optional[str], host: Optional[str]) -> Optional[str]:
        """Record ``host`` for ``key``; return the host before it (None when this is the first)."""
        if not key or not host:
            return None
        before = self._last.get(key)
        self._last[key] = host
        return before


def session_key(session: Optional[str]) -> Optional[str]:
    """What the ledger keeps of a conversation's id: enough to group the calls of one run, never the id itself."""
    return hashlib.sha256(session.encode("utf-8")).hexdigest()[:12] if session else None


class _CacheShare:
    """What a row's prompt tokens (``input_tokens``, the whole prefill) were made of: read from the cache, written to it, or
    fresh (neither: paid at the full input price)."""

    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int

    @property
    def hit_rate(self) -> Optional[float]:
        return self.cache_read_tokens / self.input_tokens if self.input_tokens else None

    @property
    def fresh_tokens(self) -> int:
        """Prompt tokens neither read from nor written to the cache."""
        return max(0, self.input_tokens - self.cache_read_tokens - self.cache_write_tokens)


@dataclass
class Row(_CacheShare):
    model: str
    host: str
    calls: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    unpriced: int = 0
    cache_write_tokens: int = 0
    unfinished: int = 0  # streamed answers that never reached their closing event
    empty: int = 0  # answers with no token and no cost: a refusal sent as a success (part of unpriced)
    host_changes: int = 0
    refused: int = 0
    errors: int = 0


def summarize(calls: Iterable[GatewayCall]) -> list[Row]:
    """One row per model and host, most expensive first."""
    rows: dict[tuple[str, str], Row] = {}
    for call in calls:
        key = (call.model or "?", call.host or ("refused" if call.refused else "?"))
        row = rows.setdefault(key, Row(*key))
        row.calls += 1
        row.input_tokens += call.input_tokens
        row.cache_read_tokens += call.cache_read_tokens
        row.cache_write_tokens += call.cache_write_tokens
        row.output_tokens += call.output_tokens
        if call.cost_usd is None:
            row.unpriced += not call.refused and call.status < 400
        else:
            row.cost_usd += call.cost_usd
        row.host_changes += call.host_changed
        row.unfinished += call.unfinished
        row.empty += call.empty_answer
        row.refused += call.refused is not None
        row.errors += call.status >= 400 and call.refused is None
    return sorted(rows.values(), key=lambda r: (-r.cost_usd, r.model, r.host))


@dataclass
class AgentRow(_CacheShare):
    """The calls of one agent of a harness (one system prompt)."""

    agent: str
    system_hash: str
    calls: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    models: set = field(default_factory=set)
    unfinished: int = 0
    empty: int = 0


def summarize_agents(calls: Iterable[GatewayCall]) -> list[AgentRow]:
    """One row per system prompt, most expensive first: the main agent of a harness and each of its subagents."""
    rows: dict[str, AgentRow] = {}
    for call in calls:
        key = call.system_hash or "-"
        row = rows.setdefault(key, AgentRow(agent=call.agent or "(no system prompt)", system_hash=key))
        row.calls += 1
        row.input_tokens += call.input_tokens
        row.cache_read_tokens += call.cache_read_tokens
        row.cache_write_tokens += call.cache_write_tokens
        row.output_tokens += call.output_tokens
        row.cost_usd += call.cost_usd or 0.0
        row.unfinished += call.unfinished
        row.empty += call.empty_answer
        if call.model:
            row.models.add(call.model)
    return sorted(rows.values(), key=lambda r: (-r.cost_usd, r.agent))


@dataclass
class SessionRow(_CacheShare):
    """The calls of one conversation: a run of a harness, its subagents included when they share the session."""

    session: str
    started: float
    calls: int = 0
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    models: set = field(default_factory=set)
    unfinished: int = 0
    empty: int = 0

    @property
    def prefill_per_call(self) -> Optional[float]:
        """The average prompt of a call of the run: how big the context it sent again each time was."""
        return self.input_tokens / self.calls if self.calls else None


def summarize_sessions(calls: Iterable[GatewayCall]) -> list[SessionRow]:
    """One row per session, in the order the sessions started; calls with no session share the row ``-``. The prefill of a run
    (every call's whole prompt, added up) is what it paid to send its context again and again, however well it was cached."""
    rows: dict[str, SessionRow] = {}
    for call in calls:
        key = call.session or "-"
        row = rows.setdefault(key, SessionRow(session=key, started=call.ts))
        row.started = min(row.started, call.ts)
        row.calls += 1
        row.input_tokens += call.input_tokens
        row.cache_read_tokens += call.cache_read_tokens
        row.cache_write_tokens += call.cache_write_tokens
        row.output_tokens += call.output_tokens
        row.cost_usd += call.cost_usd or 0.0
        row.unfinished += call.unfinished
        row.empty += call.empty_answer
        if call.model:
            row.models.add(call.model)
    return sorted(rows.values(), key=lambda r: (r.started, r.session))


def read_ledger(lines: Iterable[str]) -> list[GatewayCall]:
    """The calls of a ledger's lines; a line that does not parse (a write cut short) is skipped."""
    calls = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            calls.append(GatewayCall.model_validate_json(line))
        except ValueError:
            continue
    return calls
