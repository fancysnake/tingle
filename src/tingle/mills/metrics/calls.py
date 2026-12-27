"""AST-based counting of calls to a function.

A call counts once, at the line where it starts, however the formatter
wraps its arguments. Imports are not followed.

`call_count` leaves out calls that pass a keyword, and matches the callee
by its last name only: `raises` matches `pytest.raises` and any other
`raises`. `call_at_import` leaves out calls that wait in a function or
lambda body, and matches the callee by the end of its dotted name.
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
    from collections.abc import Callable, Iterable, Iterator, Mapping

    from tingle.mills.metrics.assemble import LocatedFinder
    from tingle.pacts.diff import DiffMetricContext, DiffResult
    from tingle.pacts.metrics import MetricContext, MetricResult

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
# `ast.unparse` writes every string with single quotes
_MAIN_GUARD = "__name__ == '__main__'"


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


def call_at_import(ctx: MetricContext) -> MetricResult:
    """Count the calls to one of `callees` that run when a Python file is imported.

    Returns:
        The number of calls left after `ignore_lines`, with one occurrence per call
        and the per-file counts as details.
    """
    return located_metric(ctx, find=_import_finder(ctx.params), suffix=".py")


def call_at_import_diff(ctx: DiffMetricContext) -> DiffResult:
    """Count the import-time calls starting on lines the branch added vs removed.

    Returns:
        A diff whose added occurrences are the calls on added lines and whose removed
        occurrences are the calls on removed lines. A file that is not Python
        contributes nothing.
    """
    return located_diff(ctx, find=_import_finder(ctx.params), suffix=".py")


def validate_import_params(params: Mapping[str, Any]) -> list[str]:
    """Check `callees` is a non-empty list of dotted names.

    Returns:
        One message per invalid param; empty when all are valid.
    """
    errors = validate_ignores(params)
    callees = params.get("callees")
    if (
        not isinstance(callees, list)
        or not callees
        or not all(
            isinstance(callee, str)
            and all(part.isidentifier() for part in callee.split("."))
            for callee in callees
        )
    ):
        errors.append("callees must be a list of names like now or time.time")
    return errors


def _import_finder(params: Mapping[str, Any]) -> LocatedFinder:
    """Locate every call to one of `callees` that runs at import in one file.

    Returns:
        A finder that gives one occurrence per counted call, sorted by line. It warns
        when the file has a syntax error.
    """
    callees: tuple[str, ...] = tuple(params["callees"])
    last_parts = {callee.rpartition(".")[2] for callee in callees}

    def is_callee(call: ast.Call) -> bool:
        name = _dotted_name(call.func)
        return any(name == callee or name.endswith(f".{callee}") for callee in callees)

    # a call spells its callee's last part as a word, so a file without one
    # needs no parse
    return parsed_finder(
        lambda text: not last_parts.isdisjoint(re.findall(r"\w+", text)),
        lines_of=lambda tree: _import_time_calls([tree], is_callee),
    )


def _import_time_calls(
    nodes: Iterable[ast.AST], is_callee: Callable[[ast.Call], bool]
) -> Iterator[int]:
    """Find each matching call that runs when the module is imported.

    A function or lambda body waits for a call; its decorators and default
    values run where it is defined. Annotations are left out: whether they
    run depends on the Python version and on a `__future__` import. The
    body of an `if __name__ == "__main__":` runs for a script, not an
    import.

    Yields:
        The line each such call starts on, in tree order.
    """
    for node in nodes:
        if isinstance(node, _FUNCTIONS):
            decorators = [] if isinstance(node, ast.Lambda) else node.decorator_list
            # a keyword-only parameter without a default holds None
            keyword_defaults = [value for value in node.args.kw_defaults if value]
            defaults = [*node.args.defaults, *keyword_defaults]
            yield from _import_time_calls([*decorators, *defaults], is_callee)
            continue
        if isinstance(node, ast.If) and ast.unparse(node.test) == _MAIN_GUARD:
            yield from _import_time_calls(node.orelse, is_callee)
            continue
        if isinstance(node, ast.Call) and is_callee(node):
            yield node.lineno
        yield from _import_time_calls(ast.iter_child_nodes(node), is_callee)


def _dotted_name(func: ast.expr) -> str:
    """Name what is called by its attribute chain: `datetime.now`.

    Returns:
        The names joined by dots, from the first that is a plain name or attribute:
        `time` for `now().time(...)`. An empty string when the callee is no name
        (`f()()`).
    """
    parts: list[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
    return ".".join(reversed(parts))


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
