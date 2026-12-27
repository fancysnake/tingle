"""AST-based counting of `assert` statements inside a loop body.

An assert in a loop proves nothing when the loop runs no iteration, and the
test stays green. Each assert counts once, at its own line, however deep
the loops around it nest.
"""

from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING

from tingle.mills.metrics.assemble import (
    located_diff,
    located_metric,
    parsed_finder,
    validate_ignores,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from typing import Any

    from tingle.mills.metrics.assemble import LocatedFinder
    from tingle.pacts.diff import DiffMetricContext, DiffResult
    from tingle.pacts.metrics import MetricContext, MetricResult

_LOOPS = (ast.For, ast.AsyncFor, ast.While)
# a nested function or class runs when called, not once per iteration
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def assert_in_loop(ctx: MetricContext) -> MetricResult:
    """Count the `assert` statements inside a loop body in the Python files.

    Returns:
        The number of asserts left after `ignore_lines`, with one occurrence per assert
        and the per-file counts as details.
    """
    return located_metric(ctx, find=_finder(), suffix=".py")


def assert_in_loop_diff(ctx: DiffMetricContext) -> DiffResult:
    """Count the asserts in loops on lines the branch added vs lines it removed.

    Returns:
        A diff whose added occurrences are the asserts on added lines and whose removed
        occurrences are the asserts on removed lines. A file that is not Python
        contributes nothing.
    """
    return located_diff(ctx, find=_finder(), suffix=".py")


def validate_params(params: Mapping[str, Any]) -> list[str]:
    """Check that `ignore_lines`, the only param, is valid.

    Returns:
        One message per invalid `ignore_lines` param; empty when it is valid or absent.
    """
    return validate_ignores(params)


def _finder() -> LocatedFinder:
    """Locate every assert inside a loop body in one file's source.

    Returns:
        A finder that gives one occurrence per assert, sorted by line. It warns when the
        file has a syntax error.
    """
    return parsed_finder(
        re.compile(r"\bassert\b").search,
        lines_of=lambda tree: _asserts([tree], in_loop=False),
    )


def _asserts(nodes: Iterable[ast.AST], *, in_loop: bool) -> Iterator[int]:
    """Find each assert that runs once per iteration of some loop.

    Only a loop's body repeats: its `else` clause runs once, so it keeps the
    context the loop itself sits in. The walk keeps its own stack: a
    statement nested a thousand levels deep would overflow the interpreter's.

    Yields:
        The line of each such assert, in tree order.
    """
    pending = [(node, in_loop) for node in reversed(list(nodes))]
    while pending:
        node, in_loop = pending.pop()
        if isinstance(node, ast.Assert):
            if in_loop:
                yield node.lineno
            continue
        children: list[tuple[ast.AST, bool]]
        if isinstance(node, _LOOPS):
            children = [
                *((child, True) for child in node.body),
                *((child, in_loop) for child in node.orelse),
            ]
        else:
            inside = in_loop and not isinstance(node, _SCOPES)
            children = [(child, inside) for child in ast.iter_child_nodes(node)]
        pending.extend(reversed(children))
