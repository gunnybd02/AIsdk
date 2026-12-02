"""The names of the attributes written to traces. This is the ONLY place they are spelled.

The ``gen_ai.*`` names follow the OpenTelemetry GenAI semantic conventions, which are still marked "Development": they
changed in 2026 and will change again. When they do, change this file and nothing else. The ``aisdk.*`` names are the
SDK's own and are not part of any standard.
"""

# --- OpenTelemetry GenAI (status: Development) ---------------------------------------------------------------------
OPERATION_NAME = "gen_ai.operation.name"
PROVIDER_NAME = "gen_ai.provider.name"
REQUEST_MODEL = "gen_ai.request.model"
RESPONSE_MODEL = "gen_ai.response.model"
RESPONSE_FINISH_REASONS = "gen_ai.response.finish_reasons"
USAGE_INPUT_TOKENS = "gen_ai.usage.input_tokens"
USAGE_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"
USAGE_CACHE_READ_TOKENS = "gen_ai.usage.cache_read.input_tokens"
USAGE_CACHE_WRITE_TOKENS = "gen_ai.usage.cache_creation.input_tokens"
TOOL_NAME = "gen_ai.tool.name"
TOOL_CALL_ID = "gen_ai.tool.call.id"
ERROR_TYPE = "error.type"

# operation names
OP_AGENT = "invoke_agent"
OP_CHAT = "chat"
OP_TOOL = "execute_tool"

# --- the SDK's own -------------------------------------------------------------------------------------------------
RUN_ID = "aisdk.run.id"
RUN_STOP = "aisdk.run.stop"
STEP = "aisdk.step"
COST_USD = "aisdk.usage.cost_usd"
TOOL_DURATION_S = "aisdk.tool.duration_s"
CACHE_HIT_RATE = "aisdk.usage.cache_hit_rate"
UNFINISHED = "aisdk.unfinished"  # on a span that had to be closed because the run ended (a cancel, for example)

# span events
EVENT_RETRY = "aisdk.retry"
EVENT_FALLBACK = "aisdk.fallback"
EVENT_BUDGET = "aisdk.budget_exceeded"
