# Experiment: DeepSeek implements the max_tokens fix through AIsdk

Date: 03/12/2026. Spec: [`docs/specs/max-tokens.md`](../specs/max-tokens.md). Harness: [`tests/experiments/implementer.py`](../../tests/experiments/implementer.py).

## Setup

- **Implementer:** an AIsdk agent on `deepseek/deepseek-v4.1-flash-1017` through OpenRouter, host pinned (`sail-research/fp4/us`
  or `deepinfra/fp8`), `max_tokens` 8000 per answer, money cap $0.30 per attempt.
- **Tools:** the read-only code tools MCP server (`grep`, `glob`, `read`, `ls`, `outline`, `bash`) rooted at a copy of the repository,
  plus `write_file`, `edit_file` (locked in the copy) and `run_tests` (pytest in the copy, never live).
- **Task:** the spec, word for word, and "put new tests in tests/test_truncation.py, run the whole suite until it passes".
- **Grading:** 17 acceptance tests the implementer never saw (`tests/experiments/truncation_acceptance.py`), the whole old suite of the
  copy, and the size of the diff against an untouched copy. The real repository was hashed before and after every attempt.
- **Baseline** (the untouched copy): 2 of 17 acceptance tests pass (the two that check that nothing else changes), the old suite is
  984 passed, 0 failed.

## Results

| Attempt | Host | Step cap | Stop | Model calls | Tool calls | run_tests | Cost | Time | Acceptance | Old suite failed | Files | Lines + / - |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Sail | 60 | budget | 60 | 74 | 0 | $0.011204 | 265.2 s | 16/17 | 17 | 8 | 160 / 39 |
| 2 | Sail | 120 | completed | 17 | 28 | 0 | $0.003230 | 70.9 s | 2/17 | 0 | 0 | 0 / 0 |
| 3 | Sail | 120 | completed | 89 | 100 | 10 | $0.019128 | 443.3 s | 16/17 | 0 | 10 | 473 / 38 |
| 4 | DeepInfra | 120 | completed | 89 | 104 | 7 | $0.037954 | 339.7 s | **17/17** | **0** | 10 | 411 / 31 |

All four attempts together: **$0.0715** and 18.7 minutes. Input tokens per attempt went from 0.46 to 7.6 million, 90.5% to 98.7% of
them read from the prompt cache; without the cache the same work would have cost several times more.

## What each attempt did

1. **Out of steps.** It read the code well and wrote the core of the fix: 16 of 17 acceptance tests pass. It made 28 small edits,
   **never ran the tests**, and hit the 60-step cap just after adding a call to `_say_truncated` in the command line without
   writing the function, so 16 command-line tests of the old suite fail on a `NameError`. The 17th failure is a test of ours that
   pinned a line number of `src/aisdk/core/loop.py`. Lesson: 60 steps is too few for this task, so attempts 2 to 4 had 120.
2. **Gave up silently.** After 17 calls (only reads: `read` 18, `ls` 7, `grep` 3) the run ended `completed` with an **empty
   answer** and no change. The harness did not keep the stop reason of the last call, so this cannot be proven, but the numbers point
   at the very bug of this spec: 9 791 output tokens over 17 calls, while the reading calls of the other attempts write about a
   hundred tokens each, so the last answer was most likely cut at `max_tokens` and reported as a normal end.
3. **Good, one rule missed.** It ran the tests 10 times, wrote 26 tests of its own, and left the old suite green (1 010 passed). It
   missed one rule of the spec: after an answer that is not cut, the chain of cut texts starts again, so the final text of
   `cut "a", tool call, cut "b", "c"` must be `"bc"`; it returned `"abc"`.
4. **Everything.** All 17 acceptance tests, the old suite green (1 007 passed), 7 test runs. The diff is small and in the style of the
   code: the loop stays a pure function (two new fields on `RunState`, a `_cut` helper, `CONTINUE_PROMPT`), the runner turns
   `Finish(truncated=True)` into `RunResult.stop == "truncated"` and emits `AnswerTruncated` without touching the pinned
   `RunFinished`, and the sample configuration and `examples/aisdk.toml` were updated together. No existing test was changed.

## Reading

- On this task the implementer **succeeded once in four** (attempt 4), came close twice (16/17), and failed once without saying so.
- The difference between the good and the bad attempts is **whether it ran the tests**: the two that did (3 and 4) left the old
  suite green; the two that did not (1 and 2) did not finish.
- Host matters: the DeepInfra attempt cost twice the Sail attempt with the same number of calls, and was the only one with 17/17.
  One attempt per host is not enough to call it a property of the host.
- Even the best attempt cost under four cents, and took under six minutes.

The diffs are kept as they were made: [attempt 1](attempt-1.patch), [attempt 2](attempt-2.patch) (empty), [attempt 3](attempt-3.patch),
[attempt 4](attempt-4.patch).
