"""Tools from plain Python functions: the schema comes from the signature, so nobody writes it by hand."""
import asyncio
import inspect
import json
from typing import Any, Awaitable, Callable, Optional, Union, get_type_hints, overload

from pydantic import BaseModel, ConfigDict, ValidationError, create_model

from aisdk.contract.errors import ToolError
from aisdk.contract.model import ToolSpec


def _first_paragraph(text: Optional[str]) -> str:
    if not text:
        return ""
    return " ".join(inspect.cleandoc(text).split("\n\n")[0].split())


def _arguments_model(fn: Callable[..., Any], name: str) -> type[BaseModel]:
    hints = get_type_hints(fn, include_extras=True)
    fields: dict[str, Any] = {}
    for param in inspect.signature(fn).parameters.values():
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            raise TypeError(f"tool {name}: *args and **kwargs cannot be described to a model")
        annotation = hints.get(param.name, Any)
        fields[param.name] = (annotation, ... if param.default is param.empty else param.default)
    return create_model(f"{name}_arguments", __config__=ConfigDict(extra="forbid"), **fields)


def _schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    schema.pop("title", None)
    for prop in schema.get("properties", {}).values():
        prop.pop("title", None)
    return schema


def _as_text(result: Any) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, BaseModel):
        return result.model_dump_json()
    return json.dumps(result, ensure_ascii=False, default=str)


class FunctionTool:
    """A tool made from a function, sync or async. Arguments are checked against the schema before the function runs."""

    def __init__(self, fn: Callable[..., Union[Any, Awaitable[Any]]], *, name: Optional[str] = None,
                 description: Optional[str] = None,
                 cleanup: Optional[Callable[[], Awaitable[None]]] = None) -> None:
        self._fn = fn
        self._name = name or fn.__name__
        self._model = _arguments_model(fn, self._name)
        self._spec = ToolSpec(name=self._name, description=description or _first_paragraph(inspect.getdoc(fn)),
                              input_schema=_schema(self._model))
        self._cleanup = cleanup

    @property
    def spec(self) -> ToolSpec:
        return self._spec

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """The function itself, so a decorated function can still be called directly."""
        return self._fn(*args, **kwargs)

    async def call(self, arguments: dict[str, Any]) -> str:
        """Check the arguments, run the function, and return its result as text."""
        try:
            checked = self._model.model_validate(arguments)
        except ValidationError as e:
            problems = "; ".join(f"{'.'.join(map(str, err['loc'])) or 'arguments'}: {err['msg']}" for err in e.errors())
            raise ToolError(f"invalid arguments for {self._name}: {problems}") from None
        kwargs = {key: getattr(checked, key) for key in type(checked).model_fields}
        if inspect.iscoroutinefunction(self._fn):
            result = await self._fn(**kwargs)
        else:
            result = await asyncio.to_thread(self._fn, **kwargs)
            if inspect.isawaitable(result):
                result = await result
        return _as_text(result)

    async def cleanup(self) -> None:
        """Release what the tool holds, if it was given a cleanup."""
        if self._cleanup is not None:
            await self._cleanup()


@overload
def function_tool(fn: Callable[..., Any]) -> FunctionTool: ...
@overload
def function_tool(*, name: Optional[str] = None, description: Optional[str] = None,
                  cleanup: Optional[Callable[[], Awaitable[None]]] = None) -> Callable[[Callable[..., Any]], FunctionTool]: ...


def function_tool(fn: Optional[Callable[..., Any]] = None, *, name: Optional[str] = None,
                  description: Optional[str] = None, cleanup: Optional[Callable[[], Awaitable[None]]] = None) -> Any:
    """Make a tool from a function. Use it bare (``@function_tool``) or with options (``@function_tool(name="x")``).

    The name is the function's name, the description is the first paragraph of its docstring, and the input schema comes
    from the parameter types, defaults and ``Annotated[..., Field(description=...)]``.
    """
    def wrap(target: Callable[..., Any]) -> FunctionTool:
        return FunctionTool(target, name=name, description=description, cleanup=cleanup)

    return wrap if fn is None else wrap(fn)
