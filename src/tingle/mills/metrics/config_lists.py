"""List-length metrics over TOML and INI config files.

These are the generic building blocks for counting ignored lint rules:
point them at whatever config file and key/option a linter actually uses.
"""

from __future__ import annotations

import configparser
import tomllib
from collections.abc import Callable, Iterable, Mapping
from pathlib import PurePath
from typing import Any, TypeAlias

from tingle.pacts.diff import DiffMetricContext, DiffResult
from tingle.pacts.metrics import MetricContext, MetricResult, Occurrence
from tingle.specs.config import TOML_LIST_DEFAULT_FILE

_Reader: TypeAlias = Callable[[PurePath], str | None]


def toml_list_length(ctx: MetricContext) -> MetricResult:
    """Length of the list at the dotted `key` in a TOML `file`.

    Returns:
        The number of entries, with one occurrence per entry. A table of lists gives the
        sum, with the length of each list as details. The value is 0, with a warning,
        when the file or the key cannot be read.
    """
    return _toml_count(ctx.read, ctx.params)


def toml_list_length_diff(ctx: DiffMetricContext) -> DiffResult:
    """Change in the list's length between the merge-base and now.

    Returns:
        A diff whose net is the current length minus the base length. The occurrences
        are the entries on one side only.
    """
    return _delta(_toml_count, ctx)


def ini_list_length_diff(ctx: DiffMetricContext) -> DiffResult:
    """Change in the option's entry count between the merge-base and now.

    Returns:
        A diff whose net is the current entry count minus the base entry count. The
        occurrences are the entries on one side only.
    """
    return _delta(_ini_count, ctx)


def _delta(
    count: Callable[[_Reader, Mapping[str, Any]], MetricResult], ctx: DiffMetricContext
) -> DiffResult:
    base = count(ctx.read_base, ctx.params)
    current = count(ctx.read, ctx.params)
    warnings = (
        *(f"base side: {warning}" for warning in base.warnings),
        *current.warnings,
    )
    # entry sets show WHICH entries changed; net stays count-based, so with
    # duplicate entries the occurrence lists can be shorter than the net
    base_entries = set(base.occurrences)
    current_entries = set(current.occurrences)
    return DiffResult(
        net=current.value - base.value,
        details={"base": base.value, "current": current.value},
        warnings=warnings,
        added_occurrences=tuple(
            o for o in current.occurrences if o not in base_entries
        ),
        removed_occurrences=tuple(
            o for o in base.occurrences if o not in current_entries
        ),
    )


#: Distinguishes "the key is not there" from a key whose value is None,
#: which TOML has no way to write but a walk still has to be able to say.
_MISSING = object()


def _descend_toml(read: _Reader, params: Mapping[str, Any]) -> tuple[Any, str | None]:
    """Load `file`, walk to the dotted `key`; return (value, warning).

    On any failure the value is None and the warning explains it; on
    success the warning is None. Shared by the list-length and
    array-of-tables counters so their load/navigate errors stay identical.

    Returns:
        The value at `key` and None, or None and the warning that says what failed.
    """
    file = params.get("file", TOML_LIST_DEFAULT_FILE)
    key = params["key"]

    if (text := read(PurePath(file))) is None:
        return None, f"{file}: not found or unreadable"
    try:
        data: Any = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return None, f"{file}: invalid TOML: {exc}"

    if (found := _at(data, key.split("."))) is _MISSING:
        return None, f'{file}: key "{key}" not found'
    return found, None


def _at(data: object, parts: list[str]) -> object:
    """Walk a dotted path, gathering across any array of tables it crosses.

    A key that carries on past an array of tables means it once per entry,
    and what comes back is those entries' values run together -- so one
    key reaches `ignore_imports` in every import-linter contract at once,
    and a contract that states none contributes nothing rather than one.

    Returns:
        The value at the path, a list of the gathered values when the path crosses an
        array of tables, or `_MISSING` when a part is absent.
    """
    for index, part in enumerate(parts):
        if isinstance(data, list) and all(isinstance(item, Mapping) for item in data):
            return _joined(
                found
                for item in data
                if (found := _at(item, parts[index:])) is not _MISSING
            )
        if not (isinstance(data, Mapping) and part in data):
            return _MISSING
        data = data[part]
    return data


def _joined(values: Iterable[object]) -> list[object]:
    """One list out of what each entry of an array of tables held.

    Returns:
        The values in order, with each list value replaced by its items.
    """
    gathered: list[object] = []
    for value in values:
        if isinstance(value, list):
            gathered.extend(value)
        else:
            gathered.append(value)
    return gathered


def _toml_count(read: _Reader, params: Mapping[str, Any]) -> MetricResult:
    file = params.get("file", TOML_LIST_DEFAULT_FILE)
    key = params["key"]

    data, warning = _descend_toml(read, params)
    if warning is not None:
        return _empty(warning)

    if isinstance(data, list):
        return MetricResult(value=len(data), occurrences=_entries(file, data))
    if isinstance(data, Mapping) and all(
        isinstance(value, list) for value in data.values()
    ):
        details = {str(name): len(value) for name, value in data.items()}
        occurrences = tuple(
            Occurrence(path=str(file), note=f"{name}: {entry}")
            for name, value in data.items()
            for entry in value
        )
        return MetricResult(
            value=sum(details.values()), details=details, occurrences=occurrences
        )
    return _empty(f'{file}: value at "{key}" is not a list or a table of lists')


def validate_toml_params(params: Mapping[str, Any]) -> list[str]:
    """Check `key` is a non-empty string and `file` (if given) a string.

    Returns:
        One message per param of the wrong type; empty when both are valid.
    """
    errors: list[str] = []
    key = params.get("key")
    if not isinstance(key, str) or not key:
        errors.append("key must be a non-empty string")
    if "file" in params and not isinstance(params["file"], str):
        errors.append("file must be a string")
    return errors


def toml_table_array(ctx: MetricContext) -> MetricResult:
    """Count entries of the TOML array of tables at dotted `key`.

    Returns:
        The number of tables, or of label-list elements with `explode`, with one
        occurrence each. The value is 0, with a warning, when the key does not hold an
        array of tables.
    """
    return _table_array_count(ctx.read, ctx.params)


def toml_table_array_diff(ctx: DiffMetricContext) -> DiffResult:
    """Change in the array-of-tables entry count between base and now.

    Returns:
        A diff whose net is the current entry count minus the base entry count. The
        occurrences are the entries on one side only.
    """
    return _delta(_table_array_count, ctx)


def _table_array_count(read: _Reader, params: Mapping[str, Any]) -> MetricResult:
    file = params.get("file", TOML_LIST_DEFAULT_FILE)
    key = params["key"]

    data, warning = _descend_toml(read, params)
    if warning is not None:
        return _empty(warning)
    if not isinstance(data, list) or not all(
        isinstance(entry, Mapping) for entry in data
    ):
        return _empty(f'{file}: value at "{key}" is not an array of tables')

    occurrences = _table_array_occurrences(
        str(file),
        data,
        label=params.get("label"),
        explode=bool(params.get("explode", False)),
    )
    return MetricResult(value=len(occurrences), occurrences=occurrences)


def _table_array_occurrences(
    file: str, tables: list[Mapping[str, Any]], *, label: str | None, explode: bool
) -> tuple[Occurrence, ...]:
    """One occurrence per table, or (explode) one per label-list element.

    Returns:
        The occurrences in table order. Without `explode`, each note is the label value,
        or `#<index>` when the table has no label.
    """
    occurrences: list[Occurrence] = []
    for index, table in enumerate(tables, start=1):
        if explode:
            occurrences.extend(_exploded_entries(file, table, label=label, index=index))
        else:
            note = _label_note(table, label) or f"#{index}"
            occurrences.append(Occurrence(path=file, note=note))
    return tuple(occurrences)


def _exploded_entries(
    file: str, table: Mapping[str, Any], *, label: str | None, index: int
) -> list[Occurrence]:
    if label is None or label not in table:
        return [Occurrence(path=file, note=f"#{index}")]
    value = table[label]
    values = value if isinstance(value, list) else [value]
    return [Occurrence(path=file, note=str(item)) for item in values]


def _label_note(table: Mapping[str, Any], label: str | None) -> str | None:
    """Stringified label field (list joined by ', '), or None if absent.

    Returns:
        The label value as text, a list joined by ', ', or None when `label` is None or
        the table lacks it.
    """
    if label is None or label not in table:
        return None
    value = table[label]
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


def validate_toml_table_array_params(params: Mapping[str, Any]) -> list[str]:
    """Check key/file/label types and that `explode` implies a `label`.

    Returns:
        One message per invalid param; empty when all are valid.
    """
    errors: list[str] = []
    key = params.get("key")
    if not isinstance(key, str) or not key:
        errors.append("key must be a non-empty string")
    errors.extend(
        f"{name} must be a string"
        for name in ("file", "label")
        if name in params and not isinstance(params[name], str)
    )
    if "explode" in params and not isinstance(params["explode"], bool):
        errors.append("explode must be a boolean")
    if params.get("explode") is True and not params.get("label"):
        errors.append("explode = true requires label")
    return errors


def ini_list_length(ctx: MetricContext) -> MetricResult:
    """Count comma/newline separated entries of `option` in `section`.

    Returns:
        The number of non-empty entries, with one occurrence per entry. The value is 0,
        with a warning, when the file, section or option cannot be read.
    """
    return _ini_count(ctx.read, ctx.params)


def _ini_count(read: _Reader, params: Mapping[str, Any]) -> MetricResult:
    file = params["file"]
    section = params["section"]
    option = params["option"]

    if (text := read(PurePath(file))) is None:
        return _empty(f"{file}: not found or unreadable")

    parser = configparser.ConfigParser()
    try:
        parser.read_string(text)
    except configparser.Error as exc:
        return _empty(f"{file}: invalid INI: {exc}")

    if not parser.has_section(section):
        return _empty(f'{file}: section "{section}" not found')
    if (value := parser.get(section, option, fallback=None)) is None:
        return _empty(f'{file}: option "{option}" not found in "{section}"')

    entries = [
        entry.strip()
        for entry in value.replace(",", "\n").splitlines()
        if entry.strip()
    ]
    return MetricResult(value=len(entries), occurrences=_entries(file, entries))


def validate_ini_params(params: Mapping[str, Any]) -> list[str]:
    """Check `file`, `section`, and `option` are strings.

    Returns:
        One message per given param that is not a string.
    """
    return [
        f"{name} must be a string"
        for name in ("file", "section", "option")
        if name in params and not isinstance(params[name], str)
    ]


def _entries(file: str, values: list[Any]) -> tuple[Occurrence, ...]:
    """List entries as occurrences, keeping the file's own order.

    Returns:
        One occurrence per value, with the value as its note.
    """
    return tuple(Occurrence(path=str(file), note=str(entry)) for entry in values)


def _empty(warning: str) -> MetricResult:
    return MetricResult(value=0, warnings=(warning,))
