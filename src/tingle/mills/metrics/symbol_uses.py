"""AST-based counting of references to a function or class.

Static analysis only: re-exports, string references, and getattr are
invisible. Bare symbols count every same-named name/attribute in scope.
An occurrence is attributed to the line where the reference starts.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Any

from tingle.mills.metrics.assemble import (
    FileFindings,
    accumulate_diff,
    compile_ignores,
    excusing,
    located_metric,
    per_file_result,
    presence_crossings,
    validate_ignores,
)
from tingle.pacts.metrics import MetricContext, MetricResult, Occurrence

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from collections.abc import Set as AbstractSet
    from pathlib import PurePath

    from tingle.mills.metrics.assemble import LocatedFinder
    from tingle.pacts.diff import DiffMetricContext, DiffResult, FileDiff


def symbol_uses(ctx: MetricContext) -> MetricResult:
    """Count references to the `symbol` param across the Python files.

    Returns:
        The number of references left after `ignore_lines`, with one occurrence per
        reference and the per-file counts as details.
    """
    return located_metric(ctx, find=_finder(_parts(ctx.params)), suffix=".py")


def symbol_spread(ctx: MetricContext) -> MetricResult:
    """Count the Python files referencing the `symbol` param, however often.

    The same analysis as `symbol_uses`, measuring reach instead of volume:
    a file with forty references counts once, like a file with one. It is
    the metric for a strangler fig judged by how far the legacy class has
    got, where reworking the code already using it is not the thing being
    watched.

    Returns:
        The number of files with a reference, with one occurrence per file at its first
        reference.
    """
    return per_file_result(symbol_uses(ctx))


def _finder(parts: tuple[str, ...]) -> LocatedFinder:
    """Locate every reference to the symbol in one file's source.

    Returns:
        A finder that gives one occurrence per reference, sorted by line. It warns when
        the file has a syntax error or a star import.
    """

    def find(path: PurePath, text: str) -> tuple[list[Occurrence], list[str]]:
        # every counted occurrence needs the symbol's last part somewhere in
        # the text (chains end with it, imports of the symbol name it), so a
        # file without the substring needs no parse at all
        if parts[-1] not in text:
            return [], []
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            return [], [f"skipped (syntax error: {exc.msg})"]
        lines, star_fallback = _occurrence_lines(tree, parts)
        warnings = (
            ["star import: falling back to bare-name counting"] if star_fallback else []
        )
        found = [Occurrence(path=str(path), line=line) for line in sorted(lines)]
        return found, warnings

    return find


def _parts(params: Mapping[str, Any]) -> tuple[str, ...]:
    """Split the dotted `symbol` param into the chain to look for.

    Returns:
        The names between the dots of `symbol`, in order.
    """
    return tuple(params["symbol"].split("."))


def symbol_uses_diff(ctx: DiffMetricContext) -> DiffResult:
    """Count references on lines the branch added vs lines it removed.

    Returns:
        A diff whose added occurrences are the references on added lines and whose
        removed occurrences are the references on removed lines. A file that is not
        Python contributes nothing.
    """
    find = excusing(_finder(_parts(ctx.params)), compile_ignores(ctx.params))

    def per_file(file: FileDiff) -> FileFindings:
        if file.path.suffix != ".py":
            return [], [], []
        added, added_warnings = _side_occurrences(
            ctx.read, file.path, find=find, touched=file.added_lines, side="current"
        )
        removed, removed_warnings = _side_occurrences(
            ctx.read_base, file.path, find=find, touched=file.removed_lines, side="base"
        )
        return added, removed, [*added_warnings, *removed_warnings]

    return accumulate_diff(ctx.files, per_file)


def symbol_spread_diff(ctx: DiffMetricContext) -> DiffResult:
    """Count Python files the branch spread the symbol to, and cleared it from.

    A file referencing the symbol now but not at the base is one more; a
    file that referenced it then and does not now is one less. How much of
    a referencing file the branch rewrote is beside the point, so reworking
    legacy code nets zero while one fresh file importing the class does not.

    Returns:
        A diff whose added occurrences are the files that reference the symbol only now,
        and whose removed occurrences are the files that referenced it only at the base.
    """
    return presence_crossings(ctx, find=_finder(_parts(ctx.params)), suffix=".py")


def validate_params(params: Mapping[str, Any]) -> list[str]:
    """Check `symbol` is a Python name and any `ignore_lines` compile.

    Returns:
        One message per invalid `symbol` or `ignore_lines` param; empty when both are
        valid.
    """
    errors = validate_ignores(params)
    symbol = params.get("symbol")
    if (
        not isinstance(symbol, str)
        or not symbol
        or not all(part.isidentifier() for part in symbol.split("."))
    ):
        errors.append(
            "symbol must be a Python name like OldClient or pkg.mod.OldClient"
        )
    return errors


def _side_occurrences(
    reader: Callable[[PurePath], str | None],
    path: PurePath,
    *,
    find: LocatedFinder,
    touched: AbstractSet[int],
    side: str,
) -> tuple[list[Occurrence], list[str]]:
    """Locate occurrences starting on the touched lines of one diff side.

    Each side is analysed against its own text, so a line the metric
    ignores on the branch is equally ignored in the base.

    Returns:
        The hits whose line is in `touched`, and the warnings, each prefixed with the
        path and the side. No hits and one warning when `reader` gives no text.
    """
    if not touched:
        return [], []
    if (text := reader(path)) is None:
        return [], [f"{path}: {side} side unreadable"]
    hits, warnings = find(path, text)
    found = [hit for hit in hits if hit.line in touched]
    return found, [f"{path}: {side} side: {warning}" for warning in warnings]


def _occurrence_lines(tree: ast.AST, parts: tuple[str, ...]) -> tuple[list[int], bool]:
    """Line numbers of every occurrence; flag = star-import fallback used.

    Returns:
        The line of each occurrence, and whether a star import forced bare-name
        counting.
    """
    if len(parts) == 1:
        return _bare_occurrences(tree, parts[0]), False

    bindings, import_lines, has_star_import = _collect_bindings(tree, parts)
    if has_star_import:
        return _bare_occurrences(tree, parts[-1]), True

    counter = _DottedCounter(bindings)
    counter.visit(tree)
    return [*import_lines, *counter.lines], False


def _collect_bindings(
    tree: ast.AST, parts: tuple[str, ...]
) -> tuple[dict[str, tuple[str, ...]], list[int], bool]:
    """Map local names to the attribute suffix still needed to reach the symbol.

    An empty suffix means the name is the symbol itself; every such
    binding created by an import counts as one use of the symbol, at the
    import statement's line.

    Returns:
        The bindings, the lines of the imports that bind the symbol itself, and whether
        the file has a star import.
    """
    bindings: dict[str, tuple[str, ...]] = {}
    import_lines: list[int] = []
    has_star_import = False

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _bind_plain_import(node, parts, bindings=bindings)
        elif isinstance(node, ast.ImportFrom):
            if any(alias.name == "*" for alias in node.names):
                has_star_import = True
            else:
                import_lines.extend(_bind_from_import(node, parts, bindings=bindings))

    return bindings, import_lines, has_star_import


def _bind_plain_import(
    node: ast.Import, parts: tuple[str, ...], *, bindings: dict[str, tuple[str, ...]]
) -> None:
    for alias in node.names:
        module = tuple(alias.name.split("."))
        if alias.asname is None:
            if module[0] == parts[0]:
                bindings[module[0]] = parts[1:]
            continue
        if (suffix := _align_prefix(module, parts)) is not None:
            bindings[alias.asname] = suffix


def _bind_from_import(
    node: ast.ImportFrom,
    parts: tuple[str, ...],
    *,
    bindings: dict[str, tuple[str, ...]],
) -> list[int]:
    """Bind from-imported names; return lines that import the symbol itself.

    Returns:
        The line of the statement, once per alias that binds the symbol itself.
    """
    module = tuple(node.module.split(".")) if node.module else ()
    use_lines: list[int] = []
    for alias in node.names:
        chain = (*module, alias.name)
        align = _align_prefix if node.level == 0 else _align_anywhere
        if (suffix := align(chain, parts)) is not None:
            bindings[alias.asname or alias.name] = suffix
            if not suffix:
                use_lines.append(node.lineno)
    return use_lines


def _align_prefix(
    chain: tuple[str, ...], parts: tuple[str, ...]
) -> tuple[str, ...] | None:
    if len(chain) < len(parts) + 1 and parts[: len(chain)] == chain:
        return parts[len(chain) :]
    return None


def _align_anywhere(
    chain: tuple[str, ...], parts: tuple[str, ...]
) -> tuple[str, ...] | None:
    """Best-effort alignment for relative imports, package unknown.

    Returns:
        The parts of the symbol that follow `chain`, at the first place `chain` occurs
        in `parts`; None when it occurs nowhere.
    """
    for start in range(len(parts)):
        if parts[start : start + len(chain)] == chain:
            return parts[start + len(chain) :]
    return None


class _DottedCounter(ast.NodeVisitor):
    def __init__(self, bindings: Mapping[str, tuple[str, ...]]) -> None:
        self._bindings = bindings
        self.lines: list[int] = []

    def visit_Attribute(self, node: ast.Attribute) -> None:
        chain = _attribute_chain(node)
        if chain is not None and self._matches(chain):
            self.lines.append(node.lineno)
            return  # the whole chain is one use; do not descend
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if self._bindings.get(node.id) == ():
            self.lines.append(node.lineno)

    def _matches(self, chain: tuple[str, ...]) -> bool:
        suffix = self._bindings.get(chain[0])
        if suffix is None or len(chain) < 1 + len(suffix):
            return False
        return chain[1 : 1 + len(suffix)] == suffix


def _attribute_chain(node: ast.Attribute) -> tuple[str, ...] | None:
    names: list[str] = []
    current: ast.expr = node
    while isinstance(current, ast.Attribute):
        names.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    names.append(current.id)
    return tuple(reversed(names))


def _bare_occurrences(tree: ast.AST, name: str) -> list[int]:
    counter = _BareCounter(name)
    counter.visit(tree)
    return counter.lines


class _BareCounter(ast.NodeVisitor):
    def __init__(self, name: str) -> None:
        self._name = name
        self.lines: list[int] = []

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == self._name:
            self.lines.append(node.lineno)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr == self._name:
            self.lines.append(node.lineno)
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if self._name in {alias.name.split(".")[-1], alias.asname}:
                self.lines.append(node.lineno)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if self._name in {alias.name, alias.asname}:
                self.lines.append(node.lineno)
