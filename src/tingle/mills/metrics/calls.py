"""AST-based counting of calls to a function.

A call counts once, at the line where it starts, however the formatter
wraps its arguments. Imports are not followed.

Calls that pass a keyword are left out, and the callee matches by its last
name only: `raises` matches `pytest.raises` and any other `raises`.
"""

from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, Any

from tingle.mills.metrics.assemble import (
    located_diff,
    located_metric,
    parsed_finder,
    validate_ignores,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from tingle.mills.metrics.assemble import LocatedFinder
    from tingle.pacts.diff import DiffMetricContext, DiffResult
    from tingle.pacts.metrics import MetricContext, MetricResult


def call_count(ctx: MetricContext) -> MetricResult:
    """Count the calls to `callee` in the Python files that pass none of `keywords`.

    Returns:
        The number of calls left after `ignore_lines`, with one occurrence per call
        and the per-file counts as details.
    """
    return located_metric(ctx, find=_finder(ctx.params), suffix=".py")


def call_count_diff(ctx: DiffMetricContext) -> DiffResult:
    """Count the calls starting on lines the branch added vs lines it removed.

    Returns:
        A diff whose added occurrences are the calls on added lines and whose removed
        occurrences are the calls on removed lines. A file that is not Python
        contributes nothing.
    """
    return located_diff(ctx, find=_finder(ctx.params), suffix=".py")


def validate_params(params: Mapping[str, Any]) -> list[str]:
    """Check `callee` compiles, `keywords` are names and `position` is an index.

    Returns:
        One message per invalid param; empty when all are valid.
    """
    errors = validate_ignores(params)
    callee = params.get("callee")
    if not isinstance(callee, str) or not callee:
        errors.append("callee must be a regex like raises or (?:Magic)?Mock")
    else:
        try:
            re.compile(callee)
        except re.error as exc:
            errors.append(f"invalid callee: {exc}")
    keywords = params.get("keywords", [])
    if not isinstance(keywords, list) or not all(
        isinstance(keyword, str) and keyword.isidentifier() for keyword in keywords
    ):
        errors.append("keywords must be a list of Python names")
    position = params.get("position", 0)
    if not isinstance(position, int) or isinstance(position, bool) or position < 0:
        errors.append("position must be a whole number from 0")
    return errors


def _finder(params: Mapping[str, Any]) -> LocatedFinder:
    """Locate every call that the params count in one file's source.

    Returns:
        A finder that gives one occurrence per counted call, sorted by line. It warns
        when the file has a syntax error.
    """
    callee = re.compile(params["callee"])
    keywords = frozenset(params.get("keywords", []))
    position: int | None = params.get("position")

    def lines_of(tree: ast.Module) -> Iterator[int]:
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and callee.fullmatch(_callee_name(node))
                and not _passes_keyword(node, keywords, position=position)
            ):
                yield node.lineno

    def names_callee(text: str) -> bool:
        return any(callee.fullmatch(word) for word in set(re.findall(r"\w+", text)))

    # a file without a word the callee matches needs no parse at all; the same
    # full match as the call check, so anchors and inline flags behave alike
    return parsed_finder(names_callee, lines_of=lines_of)


def _callee_name(call: ast.Call) -> str:
    """Name what is called by its last part: `raises` for `pytest.raises(...)`.

    Returns:
        The name, or an empty string when the callee is no name (`f()()`).
    """
    match call.func:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case _:
            return ""


def _passes_keyword(
    call: ast.Call, keywords: frozenset[str], *, position: int | None
) -> bool:
    """Whether the call passes one of `keywords`, or may pass it.

    `**options` may carry a keyword, and `*args` may reach the position: a
    wrong count cannot be excused, so both pass it.

    Returns:
        True when a keyword, a `**` mapping, or a positional argument at
        `position` passes it.
    """
    if any(kw.arg is None or kw.arg in keywords for kw in call.keywords):
        return True
    if position is None:
        return False
    return len(call.args) > position or any(
        isinstance(arg, ast.Starred) for arg in call.args
    )
