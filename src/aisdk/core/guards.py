"""Guards on what a tool returns: hide secrets, and mark what came from outside as untrusted.

Both are tool middleware. They work on the text of the result before the model reads it:

- **redact** replaces anything that looks like a secret (the built-in patterns, plus the user's own) with
  ``[REDACTED:<label>]``. Patterns catch what has a known shape; they will miss some secrets and may hide some harmless
  text, which is why the list can be extended.
- **untrusted** wraps the result of the tools the user names in ``<untrusted>`` tags, and keeps the content from closing
  the tag early. This marks the content as data; it does not stop a model from following an instruction inside it.
"""
import re
from fnmatch import fnmatchcase
from typing import Pattern, Sequence

from aisdk.contract.config import PolicyConfig
from aisdk.contract.errors import ConfigError
from aisdk.contract.messages import ToolCallPart, ToolResultPart
from aisdk.core.pipeline import Handler, Middleware

BUILTIN_PATTERNS: tuple[tuple[str, str], ...] = (
    ("private-key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    ("anthropic-key", r"sk-ant-[A-Za-z0-9_-]{20,}"),
    ("api-key", r"sk-[A-Za-z0-9_-]{20,}"),
    ("github-token", r"gh[pousr]_[A-Za-z0-9]{30,}"),
    ("aws-key-id", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("google-key", r"AIza[0-9A-Za-z_-]{35}"),
    ("slack-token", r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    ("jwt", r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    ("bearer", r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{20,}"),
)


def compile_patterns(extra: Sequence[str] = (), builtin: bool = True) -> list[tuple[str, Pattern[str]]]:
    """The patterns to hide: the built-in ones (unless turned off) then the user's, which are labelled ``custom``."""
    patterns = [(label, re.compile(source)) for label, source in BUILTIN_PATTERNS] if builtin else []
    for source in extra:
        try:
            patterns.append(("custom", re.compile(source)))
        except re.error as e:
            raise ConfigError(f"policy.redact: {source!r} is not a valid regular expression: {e}") from e
    return patterns


def redact(text: str, patterns: Sequence[tuple[str, Pattern[str]]]) -> str:
    """Replace every match of every pattern with ``[REDACTED:<label>]``."""
    for label, pattern in patterns:
        text = pattern.sub(f"[REDACTED:{label}]", text)
    return text


def mark_untrusted(text: str, source: str) -> str:
    """Wrap text as untrusted content from ``source``. A closing tag inside the text is broken so it cannot end the block."""
    safe = re.sub(r"</(\s*)untrusted", r"</ untrusted", text, flags=re.IGNORECASE)
    return f'<untrusted source="{source}">\n{safe}\n</untrusted>'


def guards_middleware(config: PolicyConfig) -> Middleware:
    """A tool middleware that hides secrets in results and marks the results of the ``untrusted`` tools."""
    patterns = compile_patterns(config.redact, config.redact_builtin)
    untrusted = config.untrusted

    async def middleware(call: ToolCallPart, nxt: Handler) -> ToolResultPart:
        result: ToolResultPart = await nxt(call)
        content = redact(result.content, patterns)
        if any(fnmatchcase(call.name, pattern) for pattern in untrusted):
            content = mark_untrusted(content, f"tool:{call.name}")
        return result if content == result.content else result.model_copy(update={"content": content})

    return middleware
