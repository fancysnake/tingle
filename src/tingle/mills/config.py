"""Validation of raw configuration data into a Config."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from tingle.mills.templates import apply as apply_template
from tingle.pacts.config import (
    CheckPolicy,
    CheckSpec,
    Config,
    ConfigError,
    DisplaySpec,
    MetricSpec,
    RangeSpec,
    Selection,
    SelectionError,
)
from tingle.specs.config import (
    IMPLICIT_RANGE_INCLUDE,
    IMPLICIT_RANGE_NAME,
    METRIC_NAME_RE,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tingle.pacts.metrics import MetricType

_TOP_LEVEL_KEYS = frozenset(
    {"ranges", "metrics", "templates", "diff", "check", "display"}
)
_DIFF_KEYS = frozenset({"base"})
_CHECK_KEYS = frozenset({"policy", "ignore", "strict"})
_DISPLAY_KEYS = frozenset({"guide", "loc_range"})
_RANGE_KEYS = frozenset({"include", "exclude", "default"})
# `guide` and `description` are tingle's own, so they must not reach a
# metric function as params; `ignore_lines` is a real param of the types
# that support it, and is deliberately absent here. `base` stays on the
# table after the template is merged in, so an error can name where a
# field the reader never wrote came from.
_METRIC_RESERVED_KEYS = frozenset(
    {"name", "type", "range", "ranges", "group", "guide", "description", "base"}
)


def validate(
    raw: Mapping[str, Any],
    metric_types: Mapping[str, MetricType],
    *,
    source: Path,
    templates: Mapping[str, Mapping[str, Any] | None] | None = None,
    errors: list[str] | None = None,
) -> Config:
    """Turn raw config data into a Config, or raise ConfigError with every problem.

    The project root is the directory the config file sits in, so `source`
    says both -- there is no arrangement where one is given and the other
    has to be worked out.

    A caller that has already found problems -- resolving the templates
    this config names, say -- passes them in, and they are raised together
    with whatever the config itself holds. Reporting them a round apart
    would make one fix take two runs.

    Returns:
        The config, with the directory of `source` as its root.

    Raises:
        ConfigError: When `errors` holds any problem, passed in or found
            here.
    """
    if errors is None:
        errors = []
    errors.extend(
        f'unknown top-level key "{key}"' for key in sorted(set(raw) - _TOP_LEVEL_KEYS)
    )

    ranges = _validate_ranges(raw.get("ranges", {}), errors)
    metrics = _validate_metrics(
        raw.get("metrics", []),
        metric_types,
        ranges=ranges,
        templates=templates or {},
        errors=errors,
    )
    default_range = _resolve_default_range(ranges, errors)
    diff_base = _validate_diff(raw.get("diff", {}), errors)
    check = _validate_check(raw.get("check", {}), metrics=metrics, errors=errors)
    display = _validate_display(raw.get("display", {}), ranges=ranges, errors=errors)

    if errors:
        raise ConfigError(errors)
    return Config(
        root=source.parent,
        source=source,
        ranges=ranges,
        metrics=metrics,
        default_range=default_range,
        diff_base=diff_base,
        check=check,
        display=display,
    )


def asks_for_strict(raw: Mapping[str, Any]) -> bool:
    """Whether a raw config asks for `[check] strict`.

    Anything but a plain no counts: a malformed value fails validation, and
    has to reach that failure rather than read as off.

    Returns:
        False only when `strict` is absent or false; True for any other
        value.
    """
    return _stated_strict(raw.get("check", {})) is not False


def _stated_strict(raw_check: object) -> object:
    """Read `[check] strict` as written; None when `[check]` is no table.

    Returns:
        The value of `strict`; False when the key is absent, None when
        `[check]` is no table.
    """
    return raw_check.get("strict", False) if isinstance(raw_check, Mapping) else None


def narrowed(config: Config, selection: Selection) -> Config:
    """Return the config holding only the metrics a selection asks for.

    A selection is a narrower config, not a filter the run has to carry:
    once this has been applied, everything downstream measures whatever
    `config.metrics` holds and never learns a selection existed.

    Every name is checked before anything runs, and both axes report at
    once: a command line that misspelled a metric and a group is told
    about both rather than about whichever was looked at first.

    Returns:
        The same config when the selection asks for everything. Else a
        copy with only the metrics that are named or are in a named
        group.

    Raises:
        SelectionError: When the selection names a metric or a group
            that the config does not have.
    """
    if selection.everything:
        return config
    names = {spec.name for spec in config.metrics}
    groups = {spec.group for spec in config.metrics if spec.group is not None}
    errors = [
        f'unknown metric "{name}"' for name in sorted(set(selection.metrics) - names)
    ] + [f'unknown group "{name}"' for name in sorted(set(selection.groups) - groups)]
    if errors:
        raise SelectionError(errors)
    return replace(
        config,
        metrics=tuple(
            spec
            for spec in config.metrics
            if spec.name in selection.metrics or spec.group in selection.groups
        ),
    )


def _validate_ranges(raw_ranges: object, errors: list[str]) -> dict[str, RangeSpec]:
    if not isinstance(raw_ranges, Mapping):
        errors.append("[ranges] must be a table")
        return {}

    ranges: dict[str, RangeSpec] = {}
    for name, table in raw_ranges.items():
        label = f'range "{name}"'
        if not isinstance(table, Mapping):
            errors.append(f"{label}: must be a table")
            continue
        errors.extend(
            f'{label}: unknown key "{key}"' for key in sorted(set(table) - _RANGE_KEYS)
        )

        include = _string_list(
            table.get("include"), label=f"{label}: include", errors=errors
        )
        if include is not None and not include:
            errors.append(f"{label}: include must not be empty")
            include = None
        if "include" not in table:
            errors.append(f"{label}: missing include")

        exclude = _string_list(
            table.get("exclude", []), label=f"{label}: exclude", errors=errors
        )

        default = table.get("default", False)
        if not isinstance(default, bool):
            errors.append(f"{label}: default must be a boolean")
            default = False

        if include is not None and exclude is not None:
            ranges[name] = RangeSpec(
                name=name,
                include=tuple(include),
                exclude=tuple(exclude),
                default=default,
            )
    return ranges


def _validate_metrics(
    raw_metrics: object,
    metric_types: Mapping[str, MetricType],
    *,
    ranges: Mapping[str, RangeSpec],
    templates: Mapping[str, Mapping[str, Any] | None],
    errors: list[str],
) -> tuple[MetricSpec, ...]:
    if not isinstance(raw_metrics, list):
        errors.append("[[metrics]] must be an array of tables")
        return ()

    metrics: list[MetricSpec] = []
    seen_names: set[str] = set()
    for index, table in enumerate(raw_metrics):
        if not isinstance(table, Mapping):
            errors.append(f"metrics[{index}]: must be a table")
            continue

        if (effective := _based(table, templates, index=index, errors=errors)) is None:
            continue
        named = _metric_name(
            effective, index=index, seen_names=seen_names, errors=errors
        )
        spec = _metric_spec(
            effective, metric_types, named=named, ranges=ranges, errors=errors
        )
        if spec is not None:
            metrics.append(spec)
    return tuple(metrics)


def _based(
    table: Mapping[str, Any],
    templates: Mapping[str, Mapping[str, Any] | None],
    *,
    index: int,
    errors: list[str],
) -> Mapping[str, Any] | None:
    """Merge the named template under the entry; None when the base is unusable.

    A base that broke has already been reported by the resolver, so
    nothing is said twice: the entry is simply dropped, and the errors the
    reader sees are about the template rather than about every metric that
    reached for it. That is what the resolver's `None` says outright --
    which is why "broken" is not inferred from the shape of a name here.

    Returns:
        The entry merged over its template. None when `base` is not a
        string, is unknown, or names a broken template.
    """
    if (base := table.get("base")) is None:
        return apply_template(
            None, table, label=_label(table, index=index), errors=errors
        )
    if not isinstance(base, str):
        errors.append(f"metrics[{index}]: base must be a string")
        return None
    if base not in templates:
        errors.append(f'metrics[{index}]: unknown base "{base}"')
        return None
    if (template := templates[base]) is None:
        return None
    label = _label(table, index=index, fallback=template.get("name"))
    return apply_template(template, table, label=label, errors=errors)


def _label(table: Mapping[str, Any], *, index: int, fallback: str | None = None) -> str:
    """How a metric is named in its errors: its name, else its position.

    A metric built on a template names the template too, so a complaint
    about a field the reader never wrote says where the field came from.

    Returns:
        `metric "<name>"`, or `metrics[<index>]` without a usable name,
        followed by the base in brackets when the table names one.
    """
    name = table.get("name", fallback)
    label = f'metric "{name}"' if isinstance(name, str) else f"metrics[{index}]"
    base = table.get("base")
    return f'{label} (base "{base}")' if isinstance(base, str) else label


def _metric_spec(
    table: Mapping[str, Any],
    metric_types: Mapping[str, MetricType],
    *,
    named: tuple[str | None, str],
    ranges: Mapping[str, RangeSpec],
    errors: list[str],
) -> MetricSpec | None:
    """Validate one metric's table; None when it is too broken to build.

    `named` is the metric's validated name (None when unusable) and the
    label errors are reported under, as returned by `_metric_name`.

    Everything independent of the type is checked before the type itself,
    so a metric with an unknown type still reports its other problems --
    this validator's promise is every problem in one pass.

    Returns:
        The spec. None when the type is missing or unknown, or when the
        name is unusable.
    """
    name, label = named
    range_names = _metric_ranges(table, ranges, label=label, errors=errors)
    group = _metric_group(table, label=label, errors=errors)
    guide = _metric_guide(table, label=label, errors=errors)
    description = _metric_description(table, label=label, errors=errors)
    params = {
        key: value for key, value in table.items() if key not in _METRIC_RESERVED_KEYS
    }

    if (type_name := table.get("type")) is None:
        errors.append(f"{label}: missing type (state one, or a base that has one)")
        return None
    if not isinstance(type_name, str) or type_name not in metric_types:
        errors.append(f"{label}: unknown type {type_name!r}")
        return None
    _validate_params(metric_types[type_name], params, label=label, errors=errors)

    if name is None:
        return None
    return MetricSpec(
        name=name,
        type=type_name,
        ranges=range_names,
        params=params,
        group=group,
        guide=guide,
        description=description,
    )


def _metric_guide(
    table: Mapping[str, Any], *, label: str, errors: list[str]
) -> int | None:
    """Validate the optional per-metric `guide`; None inherits [display].

    Returns:
        The guide; None when it is absent or not a positive integer.
    """
    if "guide" not in table:
        return None
    return _positive_int(table["guide"], label=f"{label}: guide", errors=errors)


def _metric_description(
    table: Mapping[str, Any], *, label: str, errors: list[str]
) -> str | None:
    """Validate the optional `description`: free prose, but not empty.

    Returns:
        The description; None when it is absent or invalid.
    """
    if "description" not in table:
        return None
    description = table["description"]
    if not isinstance(description, str) or not description:
        errors.append(f"{label}: description must be a non-empty string")
        return None
    return description


def _metric_group(
    table: Mapping[str, Any], *, label: str, errors: list[str]
) -> str | None:
    """Validate the optional `group`.

    A human-facing heading, so any non-empty string is allowed (unlike
    names, which METRIC_NAME_RE constrains).

    Returns:
        The group; None when it is absent or invalid.
    """
    if "group" not in table:
        return None
    group = table["group"]
    if not isinstance(group, str) or not group:
        errors.append(f"{label}: group must be a non-empty string")
        return None
    return group


def _metric_name(
    table: Mapping[str, Any], *, index: int, seen_names: set[str], errors: list[str]
) -> tuple[str | None, str]:
    """Validate a metric's name; return it (or None) plus the error label.

    Returns:
        The name and the error label. The name is None when it is
        missing or not a string.
    """
    name = table.get("name")
    label = _label(table, index=index)
    if name is None:
        errors.append(f"{label}: missing name")
        return None, label
    if not isinstance(name, str):
        errors.append(f"{label}: name must be a string")
        return None, label
    if not METRIC_NAME_RE.match(name):
        errors.append(
            f"{label}: invalid name (allowed: letters, digits, '_', '-', '.')"
        )
    elif name in seen_names:
        errors.append(f"{label}: duplicate name")
    else:
        seen_names.add(name)
    return name, label


def _metric_ranges(
    table: Mapping[str, Any],
    ranges: Mapping[str, RangeSpec],
    *,
    label: str,
    errors: list[str],
) -> tuple[str, ...]:
    if "range" in table and "ranges" in table:
        errors.append(f'{label}: give either "range" or "ranges", not both')
        return ()

    if "range" in table:
        single = table["range"]
        if not isinstance(single, str):
            errors.append(f"{label}: range must be a string")
            return ()
        names: list[str] = [single]
    elif "ranges" in table:
        listed = _string_list(table["ranges"], label=f"{label}: ranges", errors=errors)
        if listed is None:
            return ()
        if not listed:
            errors.append(f"{label}: ranges must not be empty")
            return ()
        names = listed
    else:
        return ()

    errors.extend(
        f'{label}: unknown range "{name}"' for name in names if name not in ranges
    )
    return tuple(names)


def _validate_params(
    metric_type: MetricType, params: Mapping[str, Any], *, label: str, errors: list[str]
) -> None:
    schema = metric_type.params
    known = set(schema.required) | set(schema.optional)
    errors.extend(
        f'{label}: missing required param "{missing}"'
        for missing in sorted(set(schema.required) - set(params))
    )
    errors.extend(
        f'{label}: unknown param "{unknown}"' for unknown in sorted(set(params) - known)
    )
    if schema.validate is not None and set(schema.required) <= set(params):
        errors.extend(f"{label}: {problem}" for problem in schema.validate(params))


def _validate_diff(raw_diff: object, errors: list[str]) -> str:
    if not isinstance(raw_diff, Mapping):
        errors.append("[diff] must be a table")
        return "main"
    errors.extend(
        f'[diff]: unknown key "{key}"' for key in sorted(set(raw_diff) - _DIFF_KEYS)
    )
    base = raw_diff.get("base", "main")
    if not isinstance(base, str):
        errors.append("[diff]: base must be a string")
        return "main"
    return base or "main"


def _validate_check(
    raw_check: object, *, metrics: tuple[MetricSpec, ...], errors: list[str]
) -> CheckSpec:
    """Validate the optional `[check]` section.

    `ignore` is checked against the configured metric names, so a typo
    fails at load instead of silently ignoring nothing.

    Returns:
        The check settings, with the default in place of each invalid
        value.
    """
    if not isinstance(raw_check, Mapping):
        errors.append("[check] must be a table")
        return CheckSpec()
    errors.extend(
        f'[check]: unknown key "{key}"' for key in sorted(set(raw_check) - _CHECK_KEYS)
    )
    policy = _check_policy(raw_check.get("policy"), errors)
    ignore = _string_list(
        raw_check.get("ignore", []), label="[check]: ignore", errors=errors
    )
    known = {spec.name for spec in metrics}
    errors.extend(
        f'[check]: unknown metric "{name}" in ignore'
        for name in ignore or []
        if name not in known
    )
    strict = _stated_strict(raw_check)
    if not isinstance(strict, bool):
        errors.append("[check]: strict must be a boolean")
        strict = False
    return CheckSpec(policy=policy, ignore=tuple(ignore or ()), strict=strict)


def _check_policy(policy: object, errors: list[str]) -> CheckPolicy:
    if policy is None:
        return CheckPolicy.SUM
    by_value = {member.value: member for member in CheckPolicy}
    if not isinstance(policy, str) or policy not in by_value:
        allowed = ", ".join(by_value)
        errors.append(f"[check]: policy must be one of: {allowed}")
        return CheckPolicy.SUM
    return by_value[policy]


def _validate_display(
    raw_display: object, *, ranges: Mapping[str, RangeSpec], errors: list[str]
) -> DisplaySpec:
    """Validate the optional `[display]` section.

    An unset `guide` is not the same as one pinned to a number: unset
    means "derive it from the size of the codebase".

    Returns:
        The display settings. `guide` and `loc_range` are None when
        unset or invalid.
    """
    if not isinstance(raw_display, Mapping):
        errors.append("[display] must be a table")
        return DisplaySpec()
    errors.extend(
        f'[display]: unknown key "{key}"'
        for key in sorted(set(raw_display) - _DISPLAY_KEYS)
    )

    guide = None
    if "guide" in raw_display:
        guide = _positive_int(
            raw_display["guide"], label="[display]: guide", errors=errors
        )

    loc_range = None
    if "loc_range" in raw_display:
        loc_range = raw_display["loc_range"]
        if not isinstance(loc_range, str):
            errors.append("[display]: loc_range must be a string")
            loc_range = None
        elif loc_range not in ranges:
            errors.append(f'[display]: unknown range "{loc_range}" in loc_range')
            loc_range = None

    return DisplaySpec(guide=guide, loc_range=loc_range)


def _positive_int(value: object, *, label: str, errors: list[str]) -> int | None:
    """Validate a guide: a whole number above zero, so a ratio can divide by it.

    `bool` is a subclass of `int`, so `guide = true` would otherwise pass
    as the integer 1.

    Returns:
        The value; None when it is not a positive integer.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        errors.append(f"{label} must be a positive integer")
        return None
    return value


def _resolve_default_range(
    ranges: Mapping[str, RangeSpec], errors: list[str]
) -> RangeSpec:
    defaults = [spec for spec in ranges.values() if spec.default]
    if len(defaults) > 1:
        names = ", ".join(sorted(spec.name for spec in defaults))
        errors.append(f"only one range may set default = true (found: {names})")
    if defaults:
        return defaults[0]
    return RangeSpec(name=IMPLICIT_RANGE_NAME, include=IMPLICIT_RANGE_INCLUDE)


def _string_list(value: object, *, label: str, errors: list[str]) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        errors.append(f"{label} must be a list of strings")
        return None
    return value
