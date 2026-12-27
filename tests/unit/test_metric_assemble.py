from __future__ import annotations

import ast
from pathlib import PurePath
from typing import TYPE_CHECKING

import pytest

from tingle.mills.metrics.assemble import parsed, per_file_result, presence_crossings
from tingle.pacts.diff import DiffMetricContext, FileDiff, FileStatus
from tingle.pacts.metrics import MetricResult, Occurrence

if TYPE_CHECKING:
    from collections.abc import Mapping


def _context(
    files: tuple[FileDiff, ...],
    current: Mapping[str, str | None],
    *,
    base: Mapping[str, str | None],
    params: Mapping[str, object] | None = None,
) -> DiffMetricContext:
    return DiffMetricContext(
        files=files,
        read=lambda path: current.get(str(path)),
        read_base=lambda path: base.get(str(path)),
        params=params or {},
    )


def _find(path: PurePath, text: str) -> tuple[list[Occurrence], list[str]]:
    return [
        Occurrence(path=str(path), line=lineno)
        for lineno, line in enumerate(text.splitlines(), start=1)
        if "HIT" in line
    ], []


# parsed


def test_parsed_returns_the_tree_of_a_valid_file() -> None:
    tree, warnings = parsed("x = 1\n")

    assert tree is not None
    assert not warnings


def test_parsed_skips_a_file_with_a_syntax_error() -> None:
    tree, warnings = parsed("def broken(:\n")

    assert tree is None
    assert len(warnings) == 1
    assert warnings[0].startswith("skipped (syntax error")


@pytest.mark.parametrize(
    "source",
    (
        pytest.param("y = " + "-" * 20_000 + "1\n", id="unary-minus"),
        pytest.param("y = " + "not " * 20_000 + "1\n", id="unary-not"),
    ),
)
def test_parsed_skips_a_file_nested_too_deep(source: str) -> None:
    tree, warnings = parsed(source)

    assert tree is None
    assert warnings == ["skipped (nested too deep to parse)"]


def test_parsed_skips_a_file_when_the_parser_hits_the_recursion_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # How deep a binary chain must be to overflow depends on the Python build,
    # so raise the error the parser raises instead of building such a file.
    def overflow(_text: str) -> ast.Module:
        raise RecursionError

    monkeypatch.setattr(ast, "parse", overflow)

    tree, warnings = parsed("y = 1 + 1\n")

    assert tree is None
    assert warnings == ["skipped (nested too deep to parse)"]


# per_file_result


def test_collapses_many_hits_in_one_file_to_one() -> None:
    located = MetricResult(
        value=3,
        details={"a.py": 3},
        occurrences=(
            Occurrence(path="a.py", line=4),
            Occurrence(path="a.py", line=9),
            Occurrence(path="a.py", line=12),
        ),
    )

    result = per_file_result(located)

    assert result.value == 1
    assert [str(o) for o in result.occurrences] == ["a.py:4"]


def test_counts_each_file_once() -> None:
    located = MetricResult(
        value=4,
        details={"a.py": 3, "b.py": 1},
        occurrences=(
            Occurrence(path="a.py", line=1),
            Occurrence(path="a.py", line=2),
            Occurrence(path="a.py", line=3),
            Occurrence(path="b.py", line=7),
        ),
    )

    result = per_file_result(located)

    assert result.value == 2
    assert [str(o) for o in result.occurrences] == ["a.py:1", "b.py:7"]


def test_keeps_hit_counts_in_details() -> None:
    located = MetricResult(
        value=4,
        details={"a.py": 3, "b.py": 1},
        occurrences=(Occurrence(path="a.py", line=1), Occurrence(path="b.py", line=7)),
    )

    result = per_file_result(located)

    # details stay per-hit while the value is per-file: the report still says
    # how heavily a file is involved, so the two deliberately disagree
    assert dict(result.details) == {"a.py": 3, "b.py": 1}
    assert sum(result.details.values()) != result.value


def test_collapse_of_nothing_is_zero() -> None:
    result = per_file_result(MetricResult(value=0))

    assert result.value == 0
    assert not result.occurrences


def test_collapse_passes_warnings_through() -> None:
    located = MetricResult(value=0, warnings=("blob.bin: skipped",))

    result = per_file_result(located)

    assert result.warnings == ("blob.bin: skipped",)


def test_collapse_keeps_occurrence_without_a_line() -> None:
    located = MetricResult(value=1, occurrences=(Occurrence(path="a.py"),))

    result = per_file_result(located)

    assert result.value == 1
    assert [str(o) for o in result.occurrences] == ["a.py"]


# presence_crossings


def test_appearing_in_a_file_counts_as_added() -> None:
    file = FileDiff(path=PurePath("a.py"), status=FileStatus.MODIFIED)

    result = presence_crossings(
        _context((file,), {"a.py": "HIT\n"}, base={"a.py": "clean\n"}), find=_find
    )

    assert result.added == 1
    assert result.removed == 0
    assert result.net == 1
    assert [str(o) for o in result.added_occurrences] == ["a.py"]


def test_vanishing_from_a_file_counts_as_removed() -> None:
    file = FileDiff(path=PurePath("a.py"), status=FileStatus.MODIFIED)

    result = presence_crossings(
        _context((file,), {"a.py": "clean\n"}, base={"a.py": "HIT\n"}), find=_find
    )

    assert result.removed == 1
    assert result.net == -1
    assert [str(o) for o in result.removed_occurrences] == ["a.py"]


def test_rewriting_a_file_that_already_had_it_moves_nothing() -> None:
    file = FileDiff(
        path=PurePath("a.py"),
        status=FileStatus.MODIFIED,
        added_lines=frozenset({1, 2, 3}),
        removed_lines=frozenset({1, 2, 3}),
    )

    result = presence_crossings(
        _context((file,), {"a.py": "HIT\nHIT\nHIT\n"}, base={"a.py": "HIT\nother\n"}),
        find=_find,
    )

    assert result.net == 0
    assert result.added == 0
    assert result.removed == 0
    assert not result.details


def test_created_file_with_the_thing_counts_as_added() -> None:
    file = FileDiff(path=PurePath("new.py"), status=FileStatus.ADDED)

    result = presence_crossings(
        _context((file,), {"new.py": "HIT\n"}, base={}), find=_find
    )

    assert result.net == 1
    assert not result.warnings


def test_deleted_file_with_the_thing_counts_as_removed() -> None:
    file = FileDiff(path=PurePath("gone.py"), status=FileStatus.DELETED)

    result = presence_crossings(
        _context((file,), {}, base={"gone.py": "HIT\n"}), find=_find
    )

    assert result.net == -1
    assert not result.warnings


def test_details_carry_the_per_file_net() -> None:
    gained = FileDiff(path=PurePath("a.py"), status=FileStatus.MODIFIED)
    lost = FileDiff(path=PurePath("b.py"), status=FileStatus.MODIFIED)

    result = presence_crossings(
        _context(
            (gained, lost),
            {"a.py": "HIT\n", "b.py": "clean\n"},
            base={"a.py": "clean\n", "b.py": "HIT\n"},
        ),
        find=_find,
    )

    assert result.net == 0
    assert result.added == 1
    assert result.removed == 1
    assert dict(result.details) == {"a.py": 1, "b.py": -1}


def test_unreadable_side_warns_when_the_file_should_be_there() -> None:
    file = FileDiff(path=PurePath("a.py"), status=FileStatus.MODIFIED)

    result = presence_crossings(
        _context((file,), {"a.py": None}, base={"a.py": "HIT\n"}), find=_find
    )

    assert result.warnings == ("a.py: current side unreadable",)
    assert result.net == -1


def test_suffix_skips_files_of_other_kinds() -> None:
    file = FileDiff(path=PurePath("notes.md"), status=FileStatus.ADDED)

    result = presence_crossings(
        _context((file,), {"notes.md": "HIT\n"}, base={}), find=_find, suffix=".py"
    )

    assert result.net == 0
    assert not result.warnings


def test_a_file_neither_side_reads_says_nothing() -> None:
    # a changed binary: git reports it with no lines on either side, and a
    # thing absent from both sides has not crossed anything
    file = FileDiff(path=PurePath("logo.png"), status=FileStatus.MODIFIED)

    result = presence_crossings(
        _context((file,), {"logo.png": None}, base={"logo.png": None}), find=_find
    )

    assert result.net == 0
    assert not result.warnings


def test_ignored_lines_do_not_make_a_side_present() -> None:
    file = FileDiff(path=PurePath("a.py"), status=FileStatus.MODIFIED)

    result = presence_crossings(
        _context(
            (file,),
            {"a.py": "HIT  # excused\n"},
            base={"a.py": "clean\n"},
            params={"ignore_lines": ["# excused"]},
        ),
        find=_find,
    )

    assert result.net == 0


def test_side_warnings_are_labelled_with_file_and_side() -> None:
    def warns(path: PurePath, text: str) -> tuple[list[Occurrence], list[str]]:
        hits, _ = _find(path, text)
        return hits, ["something is odd"]

    file = FileDiff(path=PurePath("a.py"), status=FileStatus.MODIFIED)

    result = presence_crossings(
        _context((file,), {"a.py": "HIT\n"}, base={"a.py": "HIT\n"}), find=warns
    )

    # the analysis reports a bare message; which file and which side it
    # concerns is prefixed on for it
    assert result.warnings == (
        "a.py: current side: something is odd",
        "a.py: base side: something is odd",
    )
