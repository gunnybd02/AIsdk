---
name: search-codebase
description: How to find things in the AIsdk repository fast with grep, glob, outline and read, and where each layer of the code lives.
---
# Searching this codebase

AIsdk is a small Python SDK. You can answer most questions about it with a handful of searches, so keep the number of tool
calls low and read only what you need.

## Method
1. **Start from a name.** Pick the most specific word of the question (a class, a function, a config key) and run `grep` with
   `output_mode: "files_with_matches"` on `src`. If more than five files match, narrow with `glob` (for example `*.py`) or
   `path`.
2. **Look at the shape before the text.** Run `outline` on the best candidate file. It lists the classes and functions with line
   numbers, so you can tell which part to read.
3. **Read a narrow range.** Use `read` with `offset` and `limit` (30 to 80 lines). Do not read a whole file unless it is short.
4. **Follow one hop.** If the code calls into another module, `grep` for that name and repeat once. Stop at two hops.
5. **Check the tests.** `grep` the name in `tests` to see what behaviour is pinned down and how it is used.
6. **Stop** as soon as you can state the flow and give a `path:line` for every claim. About ten tool calls is usually enough.

Search the content with `grep`; `glob` and `ls` only find names. Never guess a line number: take it from what `grep` or `read`
printed.

## Where things live
- `src/aisdk/contract/` data types that cross every boundary (messages, events, configuration). Nothing else is imported here.
- `src/aisdk/ports/` the interfaces the core talks to (model provider, tools, tracer, stores, approver).
- `src/aisdk/core/` the engine. The loop is `src/aisdk/core/loop.py`; the code that runs it is `src/aisdk/core/runner.py`; the object
  a developer holds is `src/aisdk/core/agent.py`.
- `src/aisdk/adapters/` implementations of the ports (Anthropic, OpenAI-compatible, MCP, files).
- `src/aisdk/testkit/` fakes for tests (a scripted model, mock tools).
- `src/aisdk/config_loader.py` turns a configuration into an agent and orders the middleware.
- `tests/` one test file per area; `docs/adr/` the design decisions.

For recipes for common questions, read the file `strategies.md` of this skill with `read_skill_file`.
