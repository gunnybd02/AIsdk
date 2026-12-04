"""Rule 5: a source file holds at most ``MAX_CODE_LINES`` lines of code. Docstrings, comments and blank lines do not count:
explaining the code is never what makes a file too big.

The files that were over the line when the rule came in are listed with the size they had; they may shrink, not grow.
``cli/main`` (429) came off the list when the gateway commands moved to ``cli/gateway``.
"""
import ast
import io
import tokenize

from archlib import sources

MAX_CODE_LINES = 400

CEILINGS = {
    "aisdk.core.runner": 408,
}

_NOT_CODE = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}


def code_lines(source: str) -> int:
    """The lines that hold code: not blank, not only a comment, not part of a docstring."""
    docstrings: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docstrings.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    lines: set[int] = set()
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type not in _NOT_CODE:
            lines.update(range(token.start[0], token.end[0] + 1))
    return len(lines - docstrings)


def sizes() -> dict[str, int]:
    return {module: code_lines(path.read_text(encoding="utf-8")) for path, module, _ in sources()}


def test_no_source_file_is_over_its_size():
    over = {m: n for m, n in sizes().items() if n > CEILINGS.get(m, MAX_CODE_LINES)}
    assert not over, f"files over {MAX_CODE_LINES} lines of code (or over their ceiling); split them by concern: {over}"


def test_every_ceiling_is_still_needed_and_above_the_line():
    current = sizes()
    for module, ceiling in CEILINGS.items():
        assert ceiling > MAX_CODE_LINES and module in current, module
        assert current[module] > MAX_CODE_LINES, f"{module} is back under {MAX_CODE_LINES} lines: take it off CEILINGS"


def test_docstrings_comments_and_blank_lines_do_not_count():
    source = '"""Module.\n\nMore."""\n\n# a comment\ndef f(x):\n    """Doc."""\n    return (x +\n            1)\n'
    assert code_lines(source) == 3
