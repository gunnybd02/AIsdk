"""Structured output: the agent's final answer as data that fits a schema, checked, and sent back to the model to fix when it
does not fit. This is how it is set in a configuration file; in code, ``Agent.run(task, output=SomeModel)`` does the same."""
from typing import Any, Literal, Optional

from pydantic import Field, model_validator

from aisdk.contract.messages import Frozen

OutputMode = Literal["tool", "native", "prompted"]
DEFAULT_OUTPUT_TOOL = "final_result"
DEFAULT_OUTPUT_DESCRIPTION = "Give the final answer of the task in exactly this shape. Call it once, when you are done."


class OutputConfig(Frozen):
    """The shape of the final answer, given one way: ``json_schema`` (a JSON Schema written in the file), ``schema_file`` (a
    path to one) or ``model`` (``module:Class`` of a pydantic model).

    ``mode`` is how the model is asked for it: ``tool`` (the default, works with every model that has tools) gives the model a
    tool named ``name`` whose input is the answer; ``native`` uses the provider's own JSON schema mode (``response_format``)
    where it has one; ``prompted`` asks for JSON in the text, for models without tools. In every mode the answer is checked
    against the schema, and a wrong one goes back to the model with what is wrong, at most ``max_retries`` times."""

    json_schema: Optional[dict[str, Any]] = None
    schema_file: Optional[str] = None
    model: Optional[str] = None
    name: str = Field(default=DEFAULT_OUTPUT_TOOL, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    description: str = DEFAULT_OUTPUT_DESCRIPTION
    mode: OutputMode = "tool"
    max_retries: int = Field(default=2, ge=0, le=10)

    @model_validator(mode="after")
    def _one_source(self) -> "OutputConfig":
        given = [n for n in ("json_schema", "schema_file", "model") if getattr(self, n) is not None]
        if len(given) != 1:
            raise ValueError("give the shape one way: json_schema, schema_file or model"
                             + (f" (got {', '.join(given)})" if given else ""))
        if self.model is not None and ":" not in self.model:
            raise ValueError("model is module:Class")
        return self
