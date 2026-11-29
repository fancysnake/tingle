"""Browsing a finished run: what is visible, and in what order.

One question is answered here -- given a report's outcomes, the sort
stack, the search query and the fold set, which rows should be drawn --
so that the interactive gate holds no view logic of its own and can be
tested without a terminal.

Every function is pure: `BrowseState` goes in, a new `BrowseState` or a
list of rows comes out. Nothing here reads a file, runs a metric, or
knows what a widget is.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from tingle.mills.display import group_summary, severity_ratio
from tingle.pacts.browse import BrowseState, Row, RowKind, Search, Sort, SortKey
from tingle.pacts.diff import DiffOutcome
from tingle.pacts.report import ERROR_STAT, UNGROUPED, net_text, stat_text

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from tingle.pacts.metrics import Occurrence
    from tingle.pacts.report import GroupSummary, MetricOutcome, ReportSection


def metric_key(name: str) -> str:
    """Identify a metric row. Metric names are unique across a config.

    Returns:
        The row key: `metric:` followed by the name.
    """
    return f"metric:{name}"


def group_key(name: str | None) -> str:
    """Identify a group row; `None` is the ungrouped section's own key.

    Returns:
        The row key: `group:` followed by the name, or bare `group:` for
        the ungrouped section.
    """
    return f"group:{name or ''}"


def start(
    sections: Sequence[ReportSection[MetricOutcome | DiffOutcome]],
) -> BrowseState:
    """Open a session over a finished report: every metric folded.

    The report's sections are taken as they are. Which group a metric
    belongs to, and what a group adds up to, were decided when the report
    was built; a session that worked them out again would be a second
    implementation of the same grouping, free to disagree with the one the
    static views draw.

    Metrics start folded and groups start open, so the listing opens as an
    outline of what was measured rather than as every located hit at once.

    Returns:
        A state that holds the sections, with the key of every metric in
        the fold set.
    """
    state = BrowseState(sections=tuple(sections))
    return replace(
        state,
        folded=frozenset(metric_key(outcome.spec.name) for outcome in state.outcomes),
    )


def push_sort(
    state: BrowseState, key: SortKey, *, descending: bool = False
) -> BrowseState:
    """Sort by `key`, keeping the previous sorts as tie-breakers.

    Sorting by name and then by type gives type-major order with names
    ordered inside each type -- the stack is what makes that work. A key
    already in the stack moves to the front rather than appearing twice,
    so asking for the same key the other way round turns the order over
    instead of stacking the key on itself.

    Returns:
        The state with `key` at the front of the sort stack.
    """
    step = Sort(key=key, descending=descending)
    return replace(state, sort=(step, *(s for s in state.sort if s.key is not key)))


def clear_sort(state: BrowseState) -> BrowseState:
    """Drop every sort, returning the rows to config order.

    Returns:
        The state with an empty sort stack.
    """
    return replace(state, sort=())


def outlined(state: BrowseState) -> bool:
    """Whether the rows still nest under group headers.

    Only while nothing is sorted, or while `group` is the sort the reader
    pushed last. Any other primary key orders metrics across the whole
    run, so a group header would sit above metrics that are not all its
    own: the headers go and each metric names its own group instead.
    Folding is not part of that -- a metric still opens on what it
    measures and what it found, which is the whole point of sorting by
    value first.

    Returns:
        True when the sort stack is empty or its first key is `group`.
    """
    return not state.sort or state.sort[0].key is SortKey.GROUP


def grouped(state: BrowseState) -> bool:
    """Whether the run has groups at all, whatever the view is doing to them.

    Read off the report's own sections rather than the visible rows, so a
    search that spared only ungrouped metrics -- or a sort that flattened
    the outline -- does not make a grouped run look flat.

    Returns:
        True when at least one section has a name.
    """
    return any(section.name is not None for section in state.sections)


def set_query(state: BrowseState, query: str) -> BrowseState:
    """Search for `query`, or leave search mode when it is empty.

    Fold gestures made during a search are part of the search: they last
    while the query does and go with it, leaving the outline the reader
    built exactly as it was.

    Returns:
        The state searching for `query`, or with no search when `query`
        is empty.
    """
    if not query:
        return replace(state, search=None)
    if state.search is None:
        return replace(state, search=Search(query=query))
    return replace(state, search=replace(state.search, query=query))


def set_fold(state: BrowseState, key: str, *, folded: bool) -> BrowseState:
    """Fold or unfold one row.

    Whether a row is folded is answered by `rows`, which resolves it for
    every row in one pass; a caller acting on a row already holds that
    answer as `Row.folded` and passes back the other one.

    During a search the gesture is recorded on the search, so that leaving
    it leaves the outline untouched.

    Returns:
        The state with the fold of the row changed: on the search while
        one is live, else in the fold set.
    """
    if (search := state.search) is not None:
        return replace(state, search=search.with_fold(key, folded=folded))
    if folded:
        return replace(state, folded=state.folded | {key})
    return replace(state, folded=state.folded - {key})


def toggle_fold_all(state: BrowseState) -> BrowseState:
    """Fold every group at once, or unfold them all once none is unfolded.

    A run with no groups anywhere -- or a flat sort, which draws no
    headers either -- has metric rows at the top level, so there the
    metrics fold instead; whatever the listing's top row is, that is what
    this collapses it to.

    Returns:
        The state with every top-level row folded when any was unfolded,
        else with all of them unfolded. The same state when no row can
        fold.
    """
    if not (top := _fold_all_rows(state)):
        return state
    folded = any(row.folded is False for row in top)
    for row in top:
        state = set_fold(state, row.key, folded=folded)
    return state


def fold_quiet_groups(state: BrowseState) -> BrowseState:
    """Fold away the groups a report has nothing to say about.

    A run's group is quiet when it measured nothing at all, a branch's
    when it moved nothing; either way it is noise beside the groups that
    did have something to report. A group holding an error is never
    quiet -- that is the one thing the reader most needs to see.

    A gesture rather than part of opening a session: a reader who folds
    everything away and then unfolds it should get their outline back,
    not this one.

    Returns:
        The state with the key of every quiet group added to the fold
        set.
    """
    quiet = frozenset(
        group_key(section.name)
        for section in _visible(state)
        if _quiet(section.summary)
    )
    return replace(state, folded=state.folded | quiet)


def rows(state: BrowseState) -> tuple[Row, ...]:
    """Every row that should be drawn, in the order it should be drawn.

    The one function the interactive gate renders; everything else here
    exists to answer it.

    Returns:
        The rows: one flat list when a sort dropped the outline, else
        nested under group headers.
    """
    sections = _visible(state)
    if not outlined(state):
        return tuple(_flat_rows(state, sections))
    return tuple(_outline_rows(state, sections))


@dataclass(frozen=True)
class _Match:
    """One metric that survived the query, and what it may show.

    `occurrences` are the hits to show when the metric is unfolded: all
    of them normally, only the matching ones when the query found the
    metric through its files. `revealed` marks that second case, where
    the metric has to be opened or the reader is left with a row that
    gives no reason for being there.
    """

    outcome: MetricOutcome | DiffOutcome
    occurrences: tuple[Occurrence, ...]
    revealed: bool


@dataclass(frozen=True)
class _Section:
    """One of the report's groups, as the query and the sort leave it.

    `summary` is the report's own wherever the query kept the whole group,
    and the sum of what survived wherever it did not: under a live query a
    group header totals what is on screen, which is the one place a
    section's sum is deliberately not the report's.
    """

    name: str | None
    matches: tuple[_Match, ...]
    summary: GroupSummary


def _visible(state: BrowseState) -> tuple[_Section, ...]:
    """Return the report's sections, as the query and the sort leave them.

    Sections holding nothing the query found are dropped whole; the rest
    keep the grouping the report already decided.

    Returns:
        The sections that still hold a match, in sort order.
    """
    searched = (_searched(section, state.search) for section in state.sections)
    return _ordered(tuple(s for s in searched if s.matches), state.sort)


def _searched(
    section: ReportSection[MetricOutcome | DiffOutcome], search: Search | None
) -> _Section:
    """Narrow one section to what the query found, re-summing only if it did.

    Returns:
        The section with only its matching metrics. The summary is the
        report's own when every metric matched, else the sum of the
        matches.
    """
    matches = _matches(section.outcomes, search)
    summary = (
        section.summary
        if len(matches) == len(section.outcomes)
        else group_summary(tuple(match.outcome for match in matches))
    )
    return _Section(name=section.name, matches=matches, summary=summary)


def _ordered(
    sections: tuple[_Section, ...], sort: tuple[Sort, ...]
) -> tuple[_Section, ...]:
    """Put the groups, and the metrics inside each, in the order to draw them.

    Config order by default, as everywhere else in tingle; by name when
    the reader sorted by group, and backwards when they asked for it that
    way. Either way the ungrouped section comes last -- it is a remainder,
    not a group with an empty name, so turning the order over does not
    lift it to the top.

    Returns:
        The sections with their matches sorted. Named sections are sorted
        by name when `group` is the first sort key; the ungrouped section
        is last.
    """
    ordered = list(sections)
    if sort and sort[0].key is SortKey.GROUP:
        named = sorted(
            (section for section in ordered if section.name is not None),
            key=lambda section: section.name or "",
            reverse=sort[0].descending,
        )
        ordered = [*named, *(s for s in ordered if s.name is None)]
    return tuple(
        replace(section, matches=tuple(_sorted(section.matches, sort)))
        for section in ordered
    )


def _matches(
    outcomes: Sequence[MetricOutcome | DiffOutcome], search: Search | None
) -> tuple[_Match, ...]:
    """Apply the query: which metrics are visible, showing which hits.

    Matching is case-sensitive substring, against everything a metric
    says about itself -- its name, its group, its description and the
    ranges it is measured over -- and against the path of every one of
    its occurrences, whether or not that occurrence is currently on
    screen. Nobody is going to unfold the whole tree before searching it.

    Returns:
        One match per visible metric, in the order given. Every metric
        when there is no search.
    """
    if search is None:
        return tuple(
            _Match(outcome, _occurrences(outcome), revealed=False)
            for outcome in outcomes
        )
    matches: list[_Match] = []
    for outcome in outcomes:
        occurrences = _occurrences(outcome)
        if _titled(outcome, search.query):
            matches.append(_Match(outcome, occurrences, revealed=False))
        elif _described(outcome, search.query):
            matches.append(_Match(outcome, occurrences, revealed=True))
        elif hits := tuple(o for o in occurrences if search.query in o.path):
            matches.append(_Match(outcome, hits, revealed=True))
    return tuple(matches)


def _titled(outcome: MetricOutcome | DiffOutcome, query: str) -> bool:
    """Whether the query matched text the metric's own row already shows.

    Its name and its group's are on screen the moment the metric is, so
    the row carries its own reason for being there and is left exactly as
    the reader had it.

    Returns:
        True when the query is in the metric's name or in its group's
        name.
    """
    return query in outcome.spec.name or query in (outcome.spec.group or "")


def _described(outcome: MetricOutcome | DiffOutcome, query: str) -> bool:
    """Whether the query matched what the metric says in its detail rows.

    A description or a range name is as much the metric's own word as its
    name is, but it is a row underneath rather than the row itself, so a
    metric found through one is opened to show it. Leaving it folded would
    give the reader a row with no visible reason for being there -- the
    very thing revealing a matched file avoids.

    Returns:
        True when the query is in the description or in a range name.
    """
    described = (outcome.spec.description or "", *outcome.range_names)
    return any(query in text for text in described)


def _occurrences(outcome: MetricOutcome | DiffOutcome) -> tuple[Occurrence, ...]:
    """Every hit a measured metric located; a diff's additions, then removals.

    Returns:
        The hits, or an empty tuple when the metric failed.
    """
    if outcome.result is None:
        return ()
    if isinstance(outcome, DiffOutcome):
        return (*outcome.result.added_occurrences, *outcome.result.removed_occurrences)
    return outcome.result.occurrences


def _outline_rows(state: BrowseState, sections: tuple[_Section, ...]) -> Iterable[Row]:
    """Group headers with their metrics, and their metrics' hits, nested.

    Yields:
        Each group header when the run has groups, then the rows of each
        metric in a group that is not folded.
    """
    has_groups = grouped(state)
    for section in sections:
        depth, parent = 0, None
        if has_groups:
            key = group_key(section.name)
            # a search reveals every group holding something it found, or
            # the metric it found would stay hidden one level up
            folded = _folded(state, key, revealed=state.search is not None)
            yield _group_row(section, key=key, folded=folded)
            if folded:
                continue
            depth, parent = 1, key
        for match in section.matches:
            yield from _metric_rows(state, match, depth=depth, parent=parent)


def _flat_rows(state: BrowseState, sections: tuple[_Section, ...]) -> Iterable[Row]:
    """Every metric of the run in one list, ordered across the groups.

    Each row carries its own group name, since there is no header above
    it saying which one it came from, and each still opens on what it
    measures and what it found: sorting by value and then reading the
    top row's files is the reason the sort exists.

    Yields:
        The rows of each metric, in sort order across all sections.
    """
    matches = _sorted(
        [match for section in sections for match in section.matches], state.sort
    )
    for match in matches:
        yield from _metric_rows(
            state, match, depth=0, parent=None, qualified=grouped(state)
        )


def _sorted(matches: Iterable[_Match], sort: tuple[Sort, ...]) -> list[_Match]:
    """Apply the sort stack, least significant key first.

    Python's sort is stable, so sorting by each key in turn from the
    bottom of the stack up leaves the most recently pushed key in charge
    and every earlier one deciding its ties. Name breaks whatever ties
    are left, so a sort is the same order twice running.

    Returns:
        A new list in sort order, or in the given order when the stack
        is empty.
    """
    if not sort:
        return list(matches)
    ordered = sorted(matches, key=lambda match: match.outcome.spec.name)
    for step in reversed(sort):
        ordered = _sorted_by(ordered, step)
    return ordered


def _sorted_by(matches: list[_Match], step: Sort) -> list[_Match]:
    """Sort by one key, leaving what that key cannot place at the end.

    A metric that failed, or one in no group at all, has no position
    under the key being applied -- which is what its sorter returning
    None means. Those go last whichever way the sort runs, rather than
    counting as zero, which under `value` would rank them debt-free and
    under a reversed `value` would put them first.

    Returns:
        The matches the key can place, sorted, then the matches it
        cannot.
    """
    sorter = _SORTERS[step.key]
    placed = [match for match in matches if sorter(match) is not None]
    unplaced = [match for match in matches if sorter(match) is None]
    placed.sort(key=sorter, reverse=step.descending)
    return [*placed, *unplaced]


#: What each key sorts a metric by, or None where it cannot place it.
_SORTERS: dict[SortKey, Callable[[_Match], Any]] = {
    SortKey.GROUP: lambda match: match.outcome.spec.group,
    SortKey.NAME: lambda match: match.outcome.spec.name,
    SortKey.TYPE: lambda match: match.outcome.spec.type,
    SortKey.VALUE: lambda match: _value(match.outcome),
    SortKey.SCORE: lambda match: _score(match.outcome),
}


def _value(outcome: MetricOutcome | DiffOutcome) -> int | None:
    """Return the number a metric measured, or None if it measured none.

    A diff's number is its standing total, not its net: a branch that
    moved nothing still sits on whatever debt was already there.

    Returns:
        A diff's total value or a run's result value; None when the
        metric failed.
    """
    if isinstance(outcome, DiffOutcome):
        return outcome.total.value if outcome.total is not None else None
    return outcome.result.value if outcome.result is not None else None


def _score(outcome: MetricOutcome | DiffOutcome) -> float | None:
    """How bad a metric's value is against its own guide, or None.

    Returns:
        The `severity_ratio` of the value against the guide; None when
        the metric has no value.
    """
    if (value := _value(outcome)) is None:
        return None
    return severity_ratio(value, outcome.guide)


def _group_row(section: _Section, *, key: str, folded: bool) -> Row:
    """Build a group header out of what its metrics add up to.

    Returns:
        A depth-0 group row whose cells show the section's name and
        summary.
    """
    return Row(
        kind=RowKind.GROUP,
        key=key,
        depth=0,
        cells=_group_cells(section.name, section.summary),
        folded=folded,
    )


def _quiet(summary: GroupSummary) -> bool:
    """Whether a group has nothing to report -- see `fold_quiet_groups`.

    Returns:
        False for a group with an error. Else True when a branch changed
        nothing, or when a run's value is 0.
    """
    if summary.has_error:
        return False
    if summary.net is not None:
        return not summary.changed
    return summary.value == 0


def _metric_rows(
    state: BrowseState,
    match: _Match,
    *,
    depth: int,
    parent: str | None,
    qualified: bool = False,
) -> Iterable[Row]:
    """Draw a metric, then what it says about itself and what it found.

    The detail lines come before the hits: what a metric measures reads
    as an introduction to the list, not a footnote after it.

    Yields:
        The metric's row. When that row is unfolded, also one row per
        detail line and one row per occurrence.
    """
    row = _metric_row(state, match, depth=depth, parent=parent, qualified=qualified)
    yield row
    if row.folded is not False:
        return
    for index, text in enumerate(_details(match.outcome)):
        yield Row(
            kind=RowKind.DETAIL,
            key=f"{row.key}/detail/{index}",
            depth=depth + 1,
            cells=(text, "", ""),
            parent=row.key,
            outcome=match.outcome,
        )
    for index, occurrence in enumerate(match.occurrences):
        yield Row(
            kind=RowKind.OCCURRENCE,
            key=f"{row.key}/{index}",
            depth=depth + 1,
            cells=(str(occurrence), "", ""),
            parent=row.key,
            outcome=match.outcome,
            occurrence=occurrence,
        )


def _details(outcome: MetricOutcome | DiffOutcome) -> tuple[str, ...]:
    """Gather what a metric says about itself: what, where, and why not.

    A metric that failed says so here rather than leaving the reader with
    an ERROR in the value column and nowhere to find out what happened.

    Returns:
        The description, the range names and the error, each only when
        present.
    """
    lines = []
    if (description := outcome.spec.description) is not None:
        lines.append(description)
    if names := outcome.range_names:
        lines.append(f"ranges: {', '.join(names)}")
    if outcome.error is not None:
        lines.append(outcome.error)
    return tuple(lines)


def _metric_row(
    state: BrowseState,
    match: _Match,
    *,
    depth: int,
    parent: str | None,
    qualified: bool,
) -> Row:
    """One metric's own row. Nothing to fold means no fold state at all.

    Returns:
        The metric row. `folded` is None when the metric has no details
        and no occurrences.
    """
    key = metric_key(match.outcome.spec.name)
    has_body = bool(match.occurrences) or bool(_details(match.outcome))
    folded = _folded(state, key, revealed=match.revealed) if has_body else None
    return Row(
        kind=RowKind.METRIC,
        key=key,
        depth=depth,
        cells=_metric_cells(match.outcome, qualified=qualified),
        folded=folded,
        parent=parent,
        outcome=match.outcome,
    )


def _group_cells(name: str | None, summary: GroupSummary) -> tuple[str, str, str]:
    label = name if name is not None else UNGROUPED
    stat = stat_text(summary.stat)
    if summary.net is not None:
        stat = f"{net_text(summary.net)} of {stat}"
    return (label, "", stat)


def _metric_cells(
    outcome: MetricOutcome | DiffOutcome, *, qualified: bool
) -> tuple[str, str, str]:
    """Name the metric, and its group too where no header is naming it.

    Returns:
        The label, the metric type and the value text.
    """
    label = outcome.spec.name
    if qualified:
        label = f"{outcome.spec.group or UNGROUPED} / {label}"
    return (label, outcome.spec.type, _stat(outcome))


def _stat(outcome: MetricOutcome | DiffOutcome) -> str:
    """Fill the value column with the number, led by the rank it earned.

    The rank is the one the mill decided when it resolved the guide, not
    a second opinion worked out here: two ladders that must agree are a
    drift waiting to happen, and this is the view that would win it.

    Returns:
        The error marker for a failed metric, the diff text for a diff,
        else the value with its rank.
    """
    if outcome.result is None:
        return ERROR_STAT
    if isinstance(outcome, DiffOutcome):
        return _diff_stat(outcome)
    return stat_text(outcome.stat)


def _diff_stat(outcome: DiffOutcome) -> str:
    """Say what a branch did to a metric, beside where the metric now stands.

    Returns:
        The net change and the standing value, led by the added and
        removed counts when both are known.
    """
    if (result := outcome.result) is None:  # pragma: no cover - caller guards
        return ERROR_STAT
    standing = f"{net_text(result.net)} of {stat_text(outcome.stat)}"
    if result.added is None or result.removed is None:
        return standing
    return f"+{result.added} / -{result.removed} ({standing})"


def _folded(state: BrowseState, key: str, *, revealed: bool) -> bool:
    """Resolve one row's fold state: gesture, then reveal, then fold set.

    Returns:
        With no search, whether the key is in the fold set. During a
        search, the gesture made on the row; without one, True only for
        a row in the fold set that the search did not reveal.
    """
    if (search := state.search) is None:
        return key in state.folded
    if (gesture := search.gesture(key)) is not None:
        return gesture
    return not revealed and key in state.folded


def _fold_all_rows(state: BrowseState) -> list[Row]:
    """Find the rows `fold all` acts on: the groups, or the metrics if none.

    Returns:
        The group rows. When there are none, the metric rows that can
        fold.
    """
    rendered = rows(state)
    if groups := [row for row in rendered if row.kind is RowKind.GROUP]:
        return groups
    return [
        row for row in rendered if row.kind is RowKind.METRIC and row.folded is not None
    ]
