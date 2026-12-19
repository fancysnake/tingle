from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from support import diff_context, metric_context, modified

from tingle.mills.metrics.calls import call_count, call_count_diff, validate_params

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tingle.pacts.metrics import MetricResult

RAISES = {"callee": "raises", "keywords": ["match"]}
MOCKS = {"callee": "(?:Magic)?Mock", "keywords": ["spec", "spec_set"], "position": 0}


def _run(code: str, params: dict[str, Any]) -> MetricResult:
    return call_count(metric_context({"test_it.py": code}, params))


@pytest.mark.parametrize(
    ("code", "expected"),
    (
        pytest.param("pytest.raises(ValueError)\n", 1, id="attribute"),
        pytest.param("raises(ValueError)\n", 1, id="name"),
        pytest.param('raises(ValueError, match="x")\n', 0, id="keyword"),
        pytest.param(
            'raises(\n    ValueError,\n    match="x",\n)\n', 0, id="keyword-wrapped"
        ),
        pytest.param(
            'raises(TypeError, match="x"), raises(ValueError)\n',
            1,
            id="keyword-on-a-neighbour",
        ),
        pytest.param("raises(ValueError, **options)\n", 0, id="double-star"),
        pytest.param("self.assertRaises(ValueError)\n", 0, id="longer-name"),
        pytest.param("raises\n", 0, id="not-called"),
    ),
)
def test_counts_the_calls_without_the_keyword(code: str, expected: int) -> None:
    assert _run(code, RAISES).value == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    (
        pytest.param("Mock()\n", 1, id="bare"),
        pytest.param('MagicMock(name="m")\n', 1, id="other-keyword"),
        pytest.param("Mock(Service)\n", 0, id="positional"),
        pytest.param("Mock(spec_set=Service)\n", 0, id="keyword"),
        pytest.param("Mock(*args)\n", 0, id="star"),
    ),
)
def test_a_positional_argument_at_the_position_passes_the_keyword(
    code: str, expected: int
) -> None:
    assert _run(code, MOCKS).value == expected


def test_a_call_of_a_call_result_is_no_call_to_the_callee() -> None:
    assert _run("raises(ValueError)()\n", RAISES).value == 1


def test_without_a_position_a_positional_argument_does_not_pass_the_keyword() -> None:
    assert _run("raises(ValueError)\n", RAISES).value == 1


def test_a_call_counts_at_the_line_it_starts_on() -> None:
    result = _run("x = 1\nraises(\n    ValueError,\n)\n", RAISES)

    assert [str(o) for o in result.occurrences] == ["test_it.py:2"]


def test_ignore_lines_excuses_a_call() -> None:
    params = {**RAISES, "ignore_lines": ["legacy"]}

    assert _run("raises(ValueError)  # legacy\nraises(KeyError)\n", params).value == 1


def test_only_python_files_are_read() -> None:
    result = call_count(metric_context({"notes.txt": "raises(ValueError)\n"}, RAISES))

    assert result.value == 0


def test_syntax_error_skips_the_file_with_a_warning() -> None:
    result = _run("raises(\n", RAISES)

    assert result.value == 0
    assert "syntax error" in result.warnings[0]


@pytest.mark.parametrize(
    "callee",
    (
        pytest.param("^raises$", id="anchored"),
        pytest.param("(?i)RAISES", id="inline-flag"),
    ),
)
def test_a_callee_regex_with_anchors_or_inline_flags_counts_the_call(
    callee: str,
) -> None:
    assert _run("raises(ValueError)\n", {"callee": callee}).value == 1


def test_a_file_without_the_callee_is_not_parsed() -> None:
    result = _run("def broken(:\n", RAISES)

    assert result.value == 0
    assert not result.warnings


def test_diff_counts_calls_starting_on_touched_lines() -> None:
    current = "raises(ValueError)\nraises(\n    KeyError,\n)\n"
    base = "raises(ValueError)\nraises(OSError)\n"
    file = modified("test_it.py", added=frozenset({2, 3}), removed=frozenset({2}))

    result = call_count_diff(
        diff_context(
            {"test_it.py": current},
            files=(file,),
            base={"test_it.py": base},
            params=RAISES,
        )
    )

    assert (result.added, result.removed, result.net) == (1, 1, 0)


@pytest.mark.parametrize(
    "params",
    (
        pytest.param({"callee": ""}, id="empty-callee"),
        pytest.param({"callee": "("}, id="callee-not-a-regex"),
        pytest.param({"callee": "raises", "keywords": "match"}, id="keywords-a-string"),
        pytest.param(
            {"callee": "raises", "keywords": ["no match"]}, id="keyword-not-a-name"
        ),
        pytest.param({"callee": "Mock", "position": -1}, id="negative-position"),
        pytest.param({"callee": "Mock", "position": True}, id="boolean-position"),
        pytest.param({"callee": "Mock", "ignore_lines": ["("]}, id="bad-ignore"),
    ),
)
def test_validate_params_rejects(params: Mapping[str, object]) -> None:
    assert validate_params(params)


def test_validate_params_accepts_the_bundled_shapes() -> None:
    assert not validate_params(RAISES)
    assert not validate_params(MOCKS)
