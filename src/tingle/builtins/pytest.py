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
    type="call_count",
    name="pytest-raises-no-match",
    group="testing",
    description="`raises` without `match`: any error of the type passes the test.",
    params={"callee": "raises", "keywords": ["match"]},
)

loop_asserts = MetricTemplate(
    type="assert_in_loop",
    name="pytest-assert-in-loop",
    group="testing",
    description="`assert` in a loop: no iteration, no assertion.",
)
