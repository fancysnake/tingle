"""Templates for pytest: tests that are declared, or pass without proving much."""

from __future__ import annotations

from tingle.pacts.config import MetricTemplate

__all__ = ["loop_asserts", "raises_without_match", "skip_marks", "xfail_marks"]

skip_marks = MetricTemplate(
    type="regex_count",
    name="pytest-skip",
    group="testing",
    description="`mark.skip` marks: tests that never run.",
    # `mark.skipif` runs whenever its condition is false, so the boundary
    # keeps a conditional skip out of a count of tests that never run.
    params={"pattern": r"mark\.skip\b"},
)

xfail_marks = MetricTemplate(
    type="regex_count",
    name="pytest-xfail",
    group="testing",
    description="`mark.xfail` marks: failures written down instead of fixed.",
    params={"pattern": r"mark\.xfail"},
)

raises_without_match = MetricTemplate(
    type="regex_count",
    name="pytest-raises-no-match",
    group="testing",
    description="`raises` without `match`: any error of the type passes the test.",
    # `match` on a later line of the call is not seen: the call still counts.
    params={"pattern": r"\braises\(", "ignore_lines": [r"\bmatch\s*="]},
)

# A spread, not a count: the pattern spans lines, and a count measures a
# branch line by line, so it would never see a loop the branch added.
loop_asserts = MetricTemplate(
    type="regex_spread",
    name="pytest-assert-in-loop",
    group="testing",
    description="Files with an `assert` in a loop: no iteration, no assertion.",
    params={
        # the backreference holds the loop's indent, so the body is every
        # line indented deeper, blank lines included
        "pattern": (
            r"^([ \t]*)(?:async[ \t]+)?(?:for|while)\b.*\n"
            r"(?:(?:\1[ \t]+.*)?\n)*?\1[ \t]+assert\b"
        ),
        "flags": ["MULTILINE"],
    },
)
