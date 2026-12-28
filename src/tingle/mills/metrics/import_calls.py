"""AST-based counting of the calls that run when a Python file is imported.

A call counts once, at the line where it starts, however the formatter
wraps its arguments. A callee matches by the end of its dotted name, or
through the file's absolute imports. A call that waits in a function or
lambda body does not count.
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
    from collections.abc import Callable, Iterator, Mapping

    from tingle.mills.metrics.assemble import LocatedFinder
    from tingle.pacts.diff import DiffMetricContext, DiffResult
    from tingle.pacts.metrics import MetricContext, MetricResult

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
# the fields, by node class name, that import never runs; `type_params` of
# every node is skipped too
_NOT_RUN_AT_IMPORT = {"AnnAssign": "annotation", "TypeAlias": "value"}


def call_at_import(ctx: MetricContext) -> MetricResult:
    """Count the calls to one of `callees` that run when a Python file is imported.

    Returns:
        The number of calls left after `ignore_lines`, with one occurrence per call
        and the per-file counts as details.
    """
    return located_metric(ctx, find=_finder(ctx.params), suffix=".py")


def call_at_import_diff(ctx: DiffMetricContext) -> DiffResult:
    """Count the import-time calls starting on lines the branch added vs removed.

    Returns:
        A diff whose added occurrences are the calls on added lines and whose removed
        occurrences are the calls on removed lines. A file that is not Python
        contributes nothing.
    """
    return located_diff(ctx, find=_finder(ctx.params), suffix=".py")


def validate_params(params: Mapping[str, Any]) -> list[str]:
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


def _finder(params: Mapping[str, Any]) -> LocatedFinder:
    """Locate every call to one of `callees` that runs at import in one file.

    Returns:
        A finder that gives one occurrence per counted call, sorted by line. It warns
        when the file does not parse.
    """
    callees: tuple[str, ...] = tuple(params["callees"])
    last_parts = {callee.rpartition(".")[2] for callee in callees}

    def matcher(tree: ast.Module) -> Callable[[ast.Call], bool]:
        imports = _imported_names(tree)

        def is_callee(call: ast.Call) -> bool:
            # the name as written counts too: an import alias may take a callee's name
            names = (_dotted_name(call.func, {}), _dotted_name(call.func, imports))
            return any(
                name == callee or name.endswith(f".{callee}")
                for name in names
                for callee in callees
            )

        return is_callee

    # a call spells its callee's last part as a word, or calls a name whose
    # import spells it, so a file without the word needs no parse
    return parsed_finder(
        lambda text: not last_parts.isdisjoint(re.findall(r"\w+", text)),
        lines_of=lambda tree: _import_time_calls(tree, matcher(tree)),
    )


def _imported_names(tree: ast.Module) -> dict[str, str]:
    """Map each name the file's absolute imports bind to its full dotted name.

    A relative import names a module of the project, not a library's. A star
    import binds names this file does not show. Neither binds anything here.

    Returns:
        `{"t": "time"}` after `import time as t`, and `{"clock": "time.time"}`
        after `from time import time as clock`.
    """
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update({a.asname: a.name for a in node.names if a.asname})
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names.update(
                {
                    a.asname or a.name: f"{node.module}.{a.name}"
                    for a in node.names
                    if a.name != "*"
                }
            )
    return names


def _import_time_calls(
    tree: ast.Module, is_callee: Callable[[ast.Call], bool]
) -> Iterator[int]:
    """Find each matching call that runs when the module is imported.

    A function or lambda body waits for a call; its decorators and default
    values run where it is defined. Annotations are left out: whether they
    run depends on the Python version and on a `__future__` import. The
    bounds of type parameters and the value of a `type` alias are left out:
    Python evaluates them only on demand. The body of an
    `if __name__ == "__main__":` runs for a script, not an import. A
    generator expression runs only its first iterable at once.

    The walk keeps its own stack: an expression nested a thousand levels
    deep would overflow the interpreter's.

    Yields:
        The line each such call starts on, in tree order.
    """
    pending: list[ast.AST] = [tree]
    while pending:
        node = pending.pop()
        children: list[ast.AST]
        if isinstance(node, _FUNCTIONS):
            decorators = [] if isinstance(node, ast.Lambda) else node.decorator_list
            # a keyword-only parameter without a default holds None
            keyword_defaults = [value for value in node.args.kw_defaults if value]
            children = [*decorators, *node.args.defaults, *keyword_defaults]
        elif isinstance(node, ast.If) and _is_main_guard(node.test):
            children = [*node.orelse]
        elif isinstance(node, ast.GeneratorExp):
            children = [node.generators[0].iter]
        else:
            if isinstance(node, ast.Call) and is_callee(node):
                yield node.lineno
            children = list(_children_at_import(node))
        pending.extend(reversed(children))


def _children_at_import(node: ast.AST) -> Iterator[ast.AST]:
    """Give the child nodes of `node` that import can run.

    The fields are chosen by name, because `ast.TypeAlias` does not exist on
    every supported Python.

    Yields:
        Each child except those in a field that import never runs.
    """
    skipped = _NOT_RUN_AT_IMPORT.get(type(node).__name__)
    for field, value in ast.iter_fields(node):
        if field in {"type_params", skipped}:
            continue
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ast.AST):
                yield child


def _is_main_guard(test: ast.expr) -> bool:
    """Whether `test` is `__name__ == "__main__"`, in either order.

    Returns:
        True for that one comparison.
    """
    match test:
        case ast.Compare(
            left=ast.Name(id="__name__"),
            ops=[ast.Eq()],
            comparators=[ast.Constant(value="__main__")],
        ) | ast.Compare(
            left=ast.Constant(value="__main__"),
            ops=[ast.Eq()],
            comparators=[ast.Name(id="__name__")],
        ):
            return True
        case _:
            return False


def _dotted_name(func: ast.expr, imports: Mapping[str, str]) -> str:
    """Name what is called by its attribute chain: `datetime.now`.

    The chain is kept up to where it stops being a name, so a callee matches by
    the end of its name: `make_clock().now()` is `now`. A plain name at the
    root is swapped for the full name its import gave it.

    Returns:
        The dotted name; empty when the callee is no name (`f()()`).
    """
    parts: list[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(imports.get(func.id, func.id))
    return ".".join(reversed(parts))
