# Spec: answers cut at max_tokens

## The problem

`AgentConfig.max_tokens` caps how many tokens ONE model answer may have. When a model reaches it, the provider stops in the middle
of the answer and the adapters report `ModelResponse.stop_reason == "max_tokens"`. Today the loop ignores that: in
`src/aisdk/core/loop.py`, an answer with no tool call always finishes the run with `stop="completed"`. A cut answer looks like a
whole one. When the cut falls inside a tool call, the half-written call is run anyway.

## What to build

### Contract (additive only; never change an existing field)

- `src/aisdk/contract/events.py`
  - `ResultStop` gains the value `"truncated"`. `RunResult.stop` may be `"truncated"`.
  - New event `AnswerTruncated(EventBase)`: `type: Literal["answer_truncated"] = "answer_truncated"`, `step: int` (the model call
    number that was cut), `output_tokens: int` (the output tokens of that answer), `continuing: bool` (True when the agent asks the
    model to go on). Add it to the `Event` union and export it from `aisdk.contract`.
  - `RunStop` and `RunFinished` do NOT change (their schema is pinned by tests). A truncated run still emits
    `RunFinished(stop="completed")`; the truncation is in `RunResult.stop` and in the `AnswerTruncated` event.
- `src/aisdk/contract/config.py`, on `AgentConfig`:
  - `on_max_tokens: Literal["stop", "continue"] = "stop"`
  - `max_continuations: int = Field(default=2, ge=0, le=10)`

### Agent and configuration

- `Agent(..., on_max_tokens="stop", max_continuations=2)`: two new keyword arguments with these defaults.
- `build_agent` / `open_agent` pass `config.on_max_tokens` and `config.max_continuations` to the agent.
- `aisdk.core.loop.CONTINUE_PROMPT` is exactly:
  `"Continue exactly where you stopped. Do not repeat anything you already wrote."`

### Behaviour

An answer is **cut** when its `stop_reason` is `"max_tokens"`.

1. **Cut, `on_max_tokens="stop"` (the default).** The run ends. `RunResult.stop == "truncated"`, `RunResult.error is None`,
   `RunResult.text` is the text of the cut answer. The event `AnswerTruncated(step=<n>, output_tokens=<n>, continuing=False)` comes
   right before `RunFinished`, and `RunFinished.stop == "completed"`.
2. **Cut, `on_max_tokens="continue"`.** While fewer than `max_continuations` continuations were made in a row: emit
   `AnswerTruncated(..., continuing=True)`, keep the cut assistant message in the conversation, add a user message whose only text is
   `CONTINUE_PROMPT`, and call the model again. A continuation is a normal model call: it is a step, its usage counts, and the budget is
   checked before it (a budget hit ends the run with `stop="budget"`, not `"truncated"`).
   - When the chain ends with an answer that is not cut, the run goes on as usual. If that answer is final, `RunResult.stop ==
     "completed"` and `RunResult.text` is the texts of the chain joined with no separator: `"".join(cut texts) + final text`.
   - When `max_continuations` continuations were made in a row and the next answer is cut again, the run ends as in rule 1, with
     `RunResult.text` = all the texts of the chain joined, and one final `AnswerTruncated(..., continuing=False)`.
   - "In a row" means: the count starts again at 0 after any answer that is not cut (for example an answer that calls tools).
   - `max_continuations=0` behaves like `"stop"`.
3. **Cut inside a tool call.** An answer that is cut and has tool calls: the tool calls are NOT run. They are removed from the assistant
   message that is kept in the conversation (its text stays; if nothing is left, the message keeps an empty text). Then rule 1 or rule
   2 applies.
4. **Everything else is unchanged.** An answer that is not cut behaves exactly as today. Sessions are saved as usual. A durable run's
   last checkpoint is `status="finished"` with `stop="truncated"`.

### Command line

`aisdk run` and `aisdk resume` exit with code **4** when `RunResult.stop == "truncated"`, and print a line containing
`cut at max_tokens` on stderr.

## Done means

- The behaviour above, with tests.
- The whole existing test suite still passes.
