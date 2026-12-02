---
name: answer-with-citations
description: How to write the final answer to a question about code - short, in a fixed shape, every claim tied to a file and line you actually read.
---
# Answering with citations

Write the final answer in this shape and nothing else:

**Summary** - two or three sentences that answer the question directly.

**Flow** - a numbered list. Each step is one sentence and ends with a citation in the form `path:line`, for example
`src/aisdk/core/loop.py:120`. Use the line where the thing is defined or where the described action happens.

**Tests** - one or two lines naming the test files that cover it, with a citation each, or "none found".

**Not verified** - anything you inferred but did not read in the code. If there is nothing, write "nothing".

## Rules
- Cite only lines you saw in a tool result. The line number comes from `grep` (the number between the colons) or from `read`
  (the number at the start of the line). Never compute or guess one.
- One citation per claim. A claim without one belongs under "Not verified".
- Use paths relative to the repository root, as the tools print them.
- Stay under 300 words. Do not paste code; describe it.
- If the search did not find the answer, say so and say what you searched for.
