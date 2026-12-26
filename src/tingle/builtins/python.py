"""Templates for the language itself, no tool required."""

from __future__ import annotations

from tingle.pacts.config import MetricTemplate

__all__ = [
    "any_used",
    "cast_used",
    "deprecated_marks",
    "import_time_clock",
    "long_files",
    "sleep_calls",
    "todo_comments",
]

_CLOCK = r"\b(?:now|today|utcnow|time\.time)\s*\("

any_used = MetricTemplate(
    type="symbol_uses",
    name="any-uses",
    group="typing",
    description="`typing.Any`: the escape hatch from every other type.",
    params={"symbol": "typing.Any"},
)

cast_used = MetricTemplate(
    type="symbol_uses",
    name="cast-uses",
    group="typing",
    description="`typing.cast`: a type asserted where it could not be inferred.",
    params={"symbol": "typing.cast"},
)

todo_comments = MetricTemplate(
    type="regex_count",
    name="todo-comments",
    group="linting",
    description="`TODO`, `FIXME`, `XXX` and `HACK`: work written down, not done.",
    params={"pattern": r"#\s*(TODO|FIXME|XXX|HACK)\b"},
)

long_files = MetricTemplate(
    type="file_count",
    name="long-files",
    group="linting",
    description="Files over 1000 lines.",
    params={"over_lines": 1000},
)

# a regex, not `symbol_uses`: `warnings`, `typing_extensions` and the
# `deprecated` package each ship the decorator, and a project may use any
deprecated_marks = MetricTemplate(
    type="regex_count",
    name="deprecated-marks",
    group="architecture",
    description="`@deprecated` decorators: code marked for removal, not removed.",
    params={"pattern": r"^\s*@(?:\w+\.)*deprecated\b", "flags": ["MULTILINE"]},
)

sleep_calls = MetricTemplate(
    type="regex_count",
    name="sleep-calls",
    group="testing",
    description="`sleep` calls: a test that waits is slow, and flakes under load.",
    # `sleep(0)` yields to the event loop and waits for nothing; a function
    # named `sleep` and a commented-out call wait for nothing either
    params={
        "pattern": r"(?<!def )\bsleep\s*\((?!\s*0(?:\.0*)?\s*\))",
        "ignore_lines": [r"^\s*#"],
    },
)

import_time_clock = MetricTemplate(
    type="regex_count",
    name="import-time-clock",
    group="testing",
    description="Clock reads at import: the value is as old as the process.",
    params={
        # an unindented line runs at import, default arguments included;
        # the lookbehind keeps out a function that is itself named `now`
        "pattern": rf"^\w.*(?<!def ){_CLOCK}",
        "flags": ["MULTILINE"],
        # a lambda body reads the clock when called; its defaults, before
        # the colon, still read it at import. A colon inside a default
        # (a dict literal) ends the parameter scan early: an undercount.
        "ignore_lines": [
            rf"\blambda\b(?:(?!{_CLOCK})[^:])*:.*{_CLOCK}",
            # a one-line def: the clock read after the closing parenthesis
            # is its body, so it waits for a call. A colon inside the return
            # type (a dict literal) ends the scan early: an undercount.
            rf"\bdef\b[^(]*\((?:(?!{_CLOCK}).)*\)\s*(?:->(?:(?!{_CLOCK})[^:])*)?:.*{_CLOCK}",
        ],
    },
)
