"""Tools made from Python functions: the schema comes from the signature."""
import asyncio
import threading
from typing import Annotated, Optional

import pytest
from pydantic import BaseModel, Field

from aisdk.contract.errors import ToolError
from aisdk.core import FunctionTool, function_tool
from aisdk.ports import Closable, Tool


def run(coro):
    return asyncio.run(coro)


@function_tool
def search(query: str, limit: int = 5, tags: Optional[list[str]] = None,
           mode: Annotated[str, Field(description="how to search")] = "fast") -> str:
    """Search the catalog.

    This second paragraph must not end up in the description.
    """
    return f"{query}|{limit}|{tags}|{mode}"


def test_the_schema_comes_from_the_types_defaults_and_field_descriptions():
    spec = search.spec
    assert spec.name == "search"
    assert spec.description == "Search the catalog."
    schema = spec.input_schema
    assert schema["type"] == "object"
    assert schema["required"] == ["query"]
    assert set(schema["properties"]) == {"query", "limit", "tags", "mode"}
    assert schema["properties"]["query"] == {"type": "string"}
    assert schema["properties"]["limit"]["type"] == "integer" and schema["properties"]["limit"]["default"] == 5
    assert schema["properties"]["mode"]["description"] == "how to search"
    assert {"type": "array", "items": {"type": "string"}} in schema["properties"]["tags"]["anyOf"]
    assert schema["additionalProperties"] is False
    assert "title" not in schema and all("title" not in p for p in schema["properties"].values())
    assert isinstance(search, Tool)


def test_a_nested_type_is_described():
    @function_tool
    def plan(steps: list[dict[str, int]], retries: int = 0):
        """Plan."""

    items = plan.spec.input_schema["properties"]["steps"]
    assert items["type"] == "array" and items["items"]["type"] == "object"
    assert plan.spec.input_schema["required"] == ["steps"]


def test_an_async_function_and_a_sync_function_both_run_and_a_sync_one_does_not_block_the_loop():
    main_thread = threading.get_ident()
    seen = {}

    @function_tool
    def sync_tool(x: int) -> str:
        seen["thread"] = threading.get_ident()
        return f"sync {x}"

    @function_tool
    async def async_tool(x: int) -> str:
        await asyncio.sleep(0)
        return f"async {x}"

    assert run(sync_tool.call({"x": 1})) == "sync 1"
    assert seen["thread"] != main_thread, "a sync function runs in a worker thread"
    assert run(async_tool.call({"x": 2})) == "async 2"


def test_arguments_that_do_not_fit_the_schema_raise_a_tool_error_that_names_the_tool_and_the_field():
    with pytest.raises(ToolError, match=r"invalid arguments for search: query"):
        run(search.call({}))
    with pytest.raises(ToolError, match=r"limit"):
        run(search.call({"query": "x", "limit": "many"}))
    with pytest.raises(ToolError, match=r"bogus"):
        run(search.call({"query": "x", "bogus": 1}))


def test_a_value_that_can_be_read_as_the_right_type_is_accepted():
    assert run(search.call({"query": "x", "limit": "3"})) == "x|3|None|fast"


def test_results_become_text():
    class Box(BaseModel):
        n: int

    @function_tool
    def pick(kind: str):
        """Pick."""
        return {"dict": {"a": [1, 2], "b": "é"}, "none": None, "model": Box(n=1), "text": "plain", "num": 7}[kind]

    assert run(pick.call({"kind": "dict"})) == '{"a": [1, 2], "b": "é"}'
    assert run(pick.call({"kind": "none"})) == ""
    assert run(pick.call({"kind": "model"})) == '{"n":1}'
    assert run(pick.call({"kind": "text"})) == "plain"
    assert run(pick.call({"kind": "num"})) == "7"


def test_the_decorator_takes_options_and_the_function_can_still_be_called_directly():
    @function_tool(name="calc", description="Do math")
    def add(a: int, b: int) -> int:
        return a + b

    assert isinstance(add, FunctionTool)
    assert (add.spec.name, add.spec.description) == ("calc", "Do math")
    assert add(2, 3) == 5


def test_a_function_with_star_arguments_cannot_be_a_tool():
    def bad(*args):
        return None

    with pytest.raises(TypeError, match="cannot be described"):
        FunctionTool(bad)


def test_cleanup_runs_the_function_given_and_does_nothing_otherwise():
    log = []

    async def release():
        log.append("released")

    held = FunctionTool(lambda: "x", name="held", cleanup=release)
    run(held.cleanup())
    assert log == ["released"]
    assert isinstance(held, Closable)
    run(search.cleanup())
