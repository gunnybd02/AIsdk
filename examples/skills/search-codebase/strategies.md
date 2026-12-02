# Search recipes for AIsdk

Each recipe is a short sequence of searches. Replace the example word with the one in your question.

## Trace a feature from configuration to the engine
1. `grep` the configuration key in `src/aisdk/contract/config.py` to find its type.
2. `grep` the same word in `src/aisdk/config_loader.py` to see where the agent is built from it.
3. `grep` it in `src/aisdk/core/agent.py`, then `src/aisdk/core/runner.py`, then `src/aisdk/core/loop.py`.
4. The order of those four files is the order of a request: configuration, build, agent, runner, loop.

## Find how a run ends or is limited
- `grep` for `Finish` and `check_budget` to see every way the loop can finish.
- The caps (steps, tokens, seconds, cost) are checked in `src/aisdk/core/budget.py`; the loop asks after each model answer and
  before each new model call.
- Cancellation is `src/aisdk/core/cancel.py`; the runner races the work against the token.

## Find who calls something
- `grep -n` style: use `output_mode: "content"` with the name and `path: "src"`. A definition starts with `def ` or `class `; every
  other hit is a use.
- Add `context: 2` when you need to see the lines around a hit.

## Find where a behaviour is tested
- `grep` the function name in `tests`, `output_mode: "files_with_matches"`, then `outline` the test file: test names are written as
  sentences that say what holds.

## Understand a decision
- `grep` the topic in `docs/adr` (the files are numbered). Each ADR has a context, the decisions, and the trade-offs.

## Anchors (these must stay true; a test checks them)
- `src/aisdk/core/loop.py` defines `step` and `RunState`.
- `src/aisdk/core/runner.py` defines `Runner`.
- `src/aisdk/core/agent.py` defines `Agent`.
- `src/aisdk/core/budget.py` defines `check_budget`.
- `src/aisdk/core/cancel.py` defines `CancelToken`.
- `src/aisdk/core/pipeline.py` defines `compose`.
- `src/aisdk/config_loader.py` defines `build_agent`.
