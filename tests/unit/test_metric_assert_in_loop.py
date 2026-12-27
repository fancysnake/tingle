from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from support import diff_context, metric_context, modified

from tingle.mills.metrics.loops import (
    assert_in_loop,
    assert_in_loop_diff,
    validate_params,
)

if TYPE_CHECKING:
    from tingle.pacts.metrics import MetricResult


def _run(code: str, **params: object) -> MetricResult:
    return assert_in_loop(metric_context({"test_it.py": code}, params))


@pytest.mark.parametrize(
    ("code", "expected"),
    (
        pytest.param("for x in xs:\n    assert x\n", 1, id="for"),
        pytest.param("while q:\n    assert q.pop()\n", 1, id="while"),
        pytest.param(
            "async def f():\n    async for x in xs:\n        assert x\n",
            1,
            id="async-for",
        ),
        pytest.param(
            "for x in xs:\n    if x:\n        assert x\n", 1, id="nested-in-if"
        ),
        pytest.param(
            "for x in xs:\n    try:\n        pass\n    except E:\n        assert x\n",
            1,
            id="in-handler",
        ),
        pytest.param(
            "for x in xs:\n    for y in x:\n        assert y\n",
            1,
            id="nested-loops-count-once",
        ),
        pytest.param(
            "for x in xs:\n    assert x\n    assert x.y\n", 2, id="two-asserts"
        ),
        pytest.param(
            "for x in xs:\n    value = x\n\n    assert value\n",
            1,
            id="blank-line-in-body",
        ),
        pytest.param("for x in xs:\n    pass\nassert xs\n", 0, id="after-the-loop"),
        pytest.param("assert xs\n", 0, id="no-loop"),
        pytest.param(
            "for x in xs:\n    pass\nelse:\n    assert xs\n", 0, id="loop-else"
        ),
        pytest.param(
            "for x in xs:\n    def check():\n        assert x\n",
            0,
            id="function-in-loop",
        ),
        pytest.param(
            "for x in xs:\n    class C:\n        assert x\n", 0, id="class-in-loop"
        ),
        pytest.param(
            "def f():\n    for x in xs:\n        pass\n    assert xs\n",
            0,
            id="loop-before-assert",
        ),
        pytest.param("for x in xs:\n    pass\n" * 40, 0, id="long-loop-without-assert"),
    ),
)
def test_counts_the_asserts_that_run_once_per_iteration(
    code: str, expected: int
) -> None:
    assert _run(code).value == expected


def test_an_expression_a_thousand_levels_deep_is_walked() -> None:
    code = "for x in xs:\n    y = " + " + ".join(["1"] * 1200) + "\n    assert x\n"

    assert _run(code).value == 1


def test_an_assert_counts_at_its_own_line() -> None:
    result = _run("x = 1\nfor y in ys:\n    pass\n    assert y\n")

    assert [str(o) for o in result.occurrences] == ["test_it.py:4"]


def test_ignore_lines_excuses_an_assert() -> None:
    code = "for x in xs:\n    assert x  # legacy\n    assert x.y\n"

    assert _run(code, ignore_lines=["legacy"]).value == 1


def test_only_python_files_are_read() -> None:
    result = assert_in_loop(
        metric_context({"notes.txt": "for x in xs:\n    assert x\n"})
    )

    assert result.value == 0


def test_syntax_error_skips_the_file_with_a_warning() -> None:
    result = _run("for x in xs:\n    assert (\n")

    assert result.value == 0
    assert "syntax error" in result.warnings[0]


def test_a_file_too_deep_to_parse_is_skipped_with_a_warning() -> None:
    # The parser's limit differs by Python version; 50,000 terms exceeds it on all.
    deep = "y = " + " + ".join(["1"] * 50_000) + "\nfor x in xs:\n    assert x\n"

    result = assert_in_loop(
        metric_context({"deep.py": deep, "ok.py": "for x in xs:\n    assert x\n"})
    )

    assert [str(o) for o in result.occurrences] == ["ok.py:2"]
    assert result.warnings == ("deep.py: skipped (nested too deep to parse)",)


def test_a_file_without_an_assert_is_not_parsed() -> None:
    result = _run("def broken(:\n")

    assert result.value == 0
    assert not result.warnings


def test_diff_counts_a_second_assert_in_a_file_that_already_has_one() -> None:
    base = "for x in xs:\n    assert x\n"
    current = "for x in xs:\n    assert x\n    assert x.y\n"
    file = modified("test_it.py", added=frozenset({3}))

    result = assert_in_loop_diff(
        diff_context({"test_it.py": current}, files=(file,), base={"test_it.py": base})
    )

    assert (result.added, result.removed, result.net) == (1, 0, 1)


def test_diff_ignores_an_assert_the_branch_did_not_touch() -> None:
    code = "for x in xs:\n    assert x\n"
    file = modified("test_it.py", added=frozenset({1}))

    result = assert_in_loop_diff(
        diff_context({"test_it.py": code}, files=(file,), base={"test_it.py": code})
    )

    assert result.net == 0


def test_validate_params() -> None:
    assert not validate_params({})
    assert not validate_params({"ignore_lines": ["legacy"]})
    assert validate_params({"ignore_lines": ["("]})
