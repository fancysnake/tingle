"""Rendering of run and diff reports: tables, listings, JSON, cobertura."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any, TypeVar

from lxml import etree
from rich.table import Table
from rich.text import Text

from tingle.pacts.config import CheckPolicy
from tingle.pacts.report import ERROR_STAT, UNGROUPED, net_text, stat_text

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from tingle.pacts.check import CheckVerdict, StrictVerdict
    from tingle.pacts.config import LibraryEntry
    from tingle.pacts.diff import DiffOutcome, DiffReport, DiffResult
    from tingle.pacts.metrics import MetricResult, Occurrence
    from tingle.pacts.report import MetricOutcome, ReportSection, RunReport

_Outcome = TypeVar("_Outcome", bound="MetricOutcome | DiffOutcome")


def _section_heading(
    section: ReportSection[_Outcome], *, has_named: bool
) -> Text | None:
    """Bold heading for a section, or None to preserve headingless output.

    The sole ungrouped section, when no named group exists, keeps today's
    heading-free output and returns None.

    Returns:
        The heading with the group's name and summed stat, or None for the sole unnamed
        section.
    """
    if section.name is None and not has_named:
        return None
    stat = stat_text(section.summary.stat)
    return Text(f"## {_group_label(section.name)}  {stat}", style="bold")


def description_line(outcome: _Outcome) -> Text | None:
    """Return the metric's own words about what it measures, if it has any.

    Returns:
        The description, indented and dimmed, or None when the metric has none.
    """
    if (description := outcome.spec.description) is None:
        return None
    return Text(f"  {description}", style="dim italic")


def report_table(report: RunReport) -> Table:
    """Compact summary table of a full run.

    Grouped, it reads as an outline: each group name heads its own metric
    rows, indented under it, with the group's summed value on the heading
    line. No separate Group column, so a heading is never mistaken for a
    nameless metric that somehow carries a value.

    Returns:
        A table with one row per metric and, when grouped, one heading row per group.
    """
    sections = report.sections
    grouped = _grouped(sections)
    numbers = [
        outcome.result.value
        for section in sections
        for outcome in section.outcomes
        if outcome.result is not None
    ]
    if grouped:
        numbers += [
            section.summary.value
            for section in sections
            if section.summary.value is not None
        ]
    width = _value_width(numbers)
    table = Table(title=str(report.root))
    table.add_column("Metric")
    table.add_column("Type")
    table.add_column("Ranges")
    table.add_column("Value", justify="right")
    for index, section in enumerate(sections):
        if index > 0:
            table.add_section()
        if grouped:
            summary = section.summary
            table.add_row(
                f"[b]{_group_label(section.name)}[/b]",
                "",
                "",
                f"[b]{stat_text(summary.stat, width=width)}[/b]",
            )
        for outcome in section.outcomes:
            value = (
                f"[red]{ERROR_STAT}[/]"
                if outcome.result is None
                else stat_text(outcome.stat, width=width)
            )
            table.add_row(
                _metric_label(outcome.spec.name, grouped=grouped),
                outcome.spec.type,
                ", ".join(outcome.range_names),
                value,
            )
    return table


def _grouped(sections: Sequence[ReportSection[_Outcome]]) -> bool:
    """Whether any section has a name, and so whether headings are drawn.

    Returns:
        True when at least one section is named.
    """
    return any(section.name is not None for section in sections)


def _metric_label(name: str, *, grouped: bool) -> str:
    """Indent a metric name under its group heading, when there are groups.

    Returns:
        The name behind a two-space indent when grouped, else the name unchanged.
    """
    return f"  {name}" if grouped else name


def _value_width(numbers: Sequence[int]) -> int:
    """Widest rendered number, so the emoji column can be aligned to it.

    Only the numbers that will actually show are passed in; errored metrics
    render no number and so are left out.

    Returns:
        The character count of the longest number, or 1 when there are no numbers.
    """
    return max((len(str(number)) for number in numbers), default=1)


def _group_label(name: str | None) -> str:
    return name if name is not None else UNGROUPED


def diff_table(report: DiffReport) -> Table:
    """Compact summary table of a branch diff.

    Grouped, it reads as an outline like `report_table`: the group name heads
    its indented metric rows, carrying the group's net beside its standing
    total. No separate Group column.

    Returns:
        A table with the added, removed, net and total cells of each metric and, when
        grouped, one heading row per group.
    """
    sections = report.sections
    grouped = _grouped(sections)
    numbers = [
        outcome.total.value
        for section in sections
        for outcome in section.outcomes
        if outcome.total is not None
    ]
    if grouped:
        numbers += [
            section.summary.value
            for section in sections
            if section.summary.value is not None
        ]
    width = _value_width(numbers)
    table = Table(title=f"{report.root} vs {report.base_ref}")
    table.add_column("Metric")
    table.add_column("Type")
    table.add_column("Added", justify="right")
    table.add_column("Removed", justify="right")
    table.add_column("Net", justify="right")
    table.add_column("Total", justify="right")
    for index, section in enumerate(sections):
        if index > 0:
            table.add_section()
        if grouped:
            summary = section.summary
            table.add_row(
                f"[b]{_group_label(section.name)}[/b]",
                "",
                "",
                "",
                _net_cell(summary.net or 0),
                # the standing debt, not the net: a net of zero is not no debt
                f"[b]{stat_text(summary.stat, width=width)}[/b]",
            )
        for outcome in section.outcomes:
            table.add_row(
                _metric_label(outcome.spec.name, grouped=grouped),
                outcome.spec.type,
                *_diff_cells(outcome, width),
            )
    return table


def _diff_cells(outcome: DiffOutcome, width: int) -> tuple[str, str, str, str]:
    """Render the added/removed/net/total cells of one diff row.

    Returns:
        The four cells in column order. An errored metric shows only the error mark, in
        the net cell.
    """
    if outcome.result is None:
        return ("", "", f"[red]{ERROR_STAT}[/]", "")
    return (
        _added_cell(outcome.result.added),
        _removed_cell(outcome.result.removed),
        _net_cell(outcome.result.net),
        stat_text(outcome.stat, width=width),
    )


def _error_lines(outcome: MetricOutcome | DiffOutcome) -> list[Text]:
    """Render an errored outcome: a red heading and a blank spacer.

    Returns:
        The line that names the metric beside the error mark, then an empty line.
    """
    return [
        Text(
            f"{outcome.spec.name} ({outcome.spec.type}): {ERROR_STAT}", style="bold red"
        ),
        Text(""),
    ]


def run_listing(report: RunReport) -> list[Text]:
    """Full report: every metric with its located occurrences.

    Returns:
        For each metric: a heading with its stat, its description if any, its
        occurrences and an empty line.
    """
    lines: list[Text] = []
    sections = report.sections
    has_named = _grouped(sections)
    for section in sections:
        if (heading := _section_heading(section, has_named=has_named)) is not None:
            lines.append(heading)
        for outcome in section.outcomes:
            if outcome.result is None:
                lines.extend(_error_lines(outcome))
                continue
            stat = stat_text(outcome.stat)
            lines.append(
                Text(f"{outcome.spec.name} ({outcome.spec.type}): {stat}", style="bold")
            )
            if (description := description_line(outcome)) is not None:
                lines.append(description)
            lines.extend(occurrence_lines(outcome.result))
            lines.append(Text(""))
    return lines


def occurrence_lines(result: MetricResult) -> list[Text]:
    """Indented occurrence lines of one metric result.

    Returns:
        One line per occurrence, or one dim placeholder line when there are none.
    """
    if not result.occurrences:
        return [Text("  (no located occurrences)", style="dim")]
    return [Text(f"  {occurrence}") for occurrence in result.occurrences]


def diff_occurrence_lines(result: DiffResult) -> list[Text]:
    """Signed, colored occurrence lines of one diff result.

    Returns:
        The added occurrences in red behind `+`, then the removed ones in green behind
        `-`; one dim placeholder line when there are neither.
    """
    if not result.added_occurrences and not result.removed_occurrences:
        return [Text("  (no located changes)", style="dim")]
    return [
        *(
            Text(f"  + {occurrence}", style="red")
            for occurrence in result.added_occurrences
        ),
        *(
            Text(f"  - {occurrence}", style="green")
            for occurrence in result.removed_occurrences
        ),
    ]


def diff_listing(report: DiffReport) -> list[Text]:
    """Full diff report: added/removed occurrences per metric.

    Returns:
        For each metric: a heading with its impact, its description if any, its signed
        occurrences and an empty line.
    """
    lines: list[Text] = []
    sections = report.sections
    has_named = _grouped(sections)
    for section in sections:
        if (heading := _section_heading(section, has_named=has_named)) is not None:
            lines.append(heading)
        for outcome in section.outcomes:
            if outcome.result is None:
                lines.extend(_error_lines(outcome))
                continue
            lines.append(_diff_heading(outcome))
            if (description := description_line(outcome)) is not None:
                lines.append(description)
            lines.extend(diff_occurrence_lines(outcome.result))
            lines.append(Text(""))
    return lines


def _diff_heading(outcome: DiffOutcome) -> Text:
    if (result := outcome.result) is None:  # pragma: no cover - guarded by caller
        return Text("")
    net = net_text(result.net)
    impact = (
        f"+{result.added} / -{result.removed} ({net})"
        if result.added is not None and result.removed is not None
        else net
    )
    return Text(f"{outcome.spec.name} ({outcome.spec.type}): {impact}", style="bold")


def check_listing(verdict: CheckVerdict) -> list[Text]:
    """List the worsened metrics and, under each, only what the branch added.

    Nothing else: no removed occurrences, no unchanged metrics, no
    summary table. What a CI log should show is the debt to answer for.

    Returns:
        The lines of each worsened metric, then the lines about a loosened config.
    """
    lines: list[Text] = []
    for outcome in verdict.worsened:
        if (result := outcome.result) is None:  # pragma: no cover - never worsened
            continue
        lines.append(
            Text(
                f"{outcome.spec.name} ({outcome.spec.type}): +{result.net}",
                style="bold red",
            )
        )
        lines.extend(
            Text(f"  + {occurrence}", style="red")
            for occurrence in result.added_occurrences
        )
        if not result.added_occurrences:
            lines.append(Text("  (no located additions)", style="dim"))
        lines.append(Text(""))
    return lines + _strict_lines(verdict.strict)


def _strict_lines(strict: StrictVerdict) -> list[Text]:
    """Name the loosening and what rode along, when the two share a branch.

    Returns:
        The skip notice if there is one; on a failure also each loosening and each file
        changed alongside it.
    """
    lines = [Text(strict.skipped, style="yellow")] if strict.skipped else []
    if not strict.failed:
        return lines
    lines.append(Text("config loosened alongside other changes:", style="bold red"))
    lines.extend(
        Text(f"  {item.subject}: {item.change}", style="red")
        for item in strict.loosened
    )
    lines.extend(Text(f"  ~ {path}", style="red") for path in strict.alongside)
    lines.append(Text(""))
    return lines


def check_success(verdict: CheckVerdict, base: str) -> Text:
    """Say the branch passed, so a green CI log cannot read as a step that never ran.

    The mirror of `check_reason`, which explains the failing side. A passing
    check printed nothing at all before, which is indistinguishable from
    tingle not having run.

    Returns:
        One green line with the count of judged metrics, and with the debt paid off when
        the net total is negative.
    """
    metrics = "metric" if verdict.judged == 1 else "metrics"
    against = f"{verdict.judged} {metrics} against {base}"
    if verdict.net_total < 0:
        paid = -verdict.net_total
        return Text(f"🎉 no new debt, and {paid} paid off: {against}", style="green")
    return Text(f"🎉 no new debt: {against}", style="green")


def check_reason(verdict: CheckVerdict) -> str:
    """One line saying what failed the branch, and by how much.

    Returns:
        `check failed:` followed by the policy reason, the strict reason, or both joined
        by `; `.
    """
    reasons = []
    if verdict.over_policy:
        reasons.append(_policy_reason(verdict))
    if verdict.strict.failed:
        reasons.append(_strict_reason(verdict.strict))
    return f"check failed: {'; '.join(reasons)}"


def _strict_reason(strict: StrictVerdict) -> str:
    loosened = ", ".join(item.subject for item in strict.loosened)
    count = len(strict.alongside)
    files = "file" if count == 1 else "files"
    return f"{loosened} loosened alongside {count} other changed {files}"


def _policy_reason(verdict: CheckVerdict) -> str:
    if verdict.policy is CheckPolicy.SUM:
        return f"metrics grew by a net +{verdict.net_total} (policy: sum)"
    grown = ", ".join(outcome.spec.name for outcome in verdict.worsened)
    return f"{grown} grew (policy: any)"


# GitHub rejects a comment over 65536 characters; the difference is left for
# the marker the pr-feedback action writes above this body
COMMENT_ROOM = 60_000


def check_markdown(report: DiffReport, verdict: CheckVerdict) -> str:
    """Render the pull request comment: the verdict, what moved, what was added.

    Every metric that changed or errored gets a row, so a reviewer sees what
    the branch paid off too; the additions list only the worsened metrics,
    as `check_listing` does. The files changed alongside a loosening and the
    additions are cut to keep the comment within `COMMENT_ROOM`.

    Returns:
        The comment body as markdown, ending in a newline.
    """
    summary = (
        f"❌ {check_reason(verdict)}"
        if verdict.failed
        else check_success(verdict, f"`{report.base_ref}`").plain
    )
    rows = [
        row
        for outcome in report.outcomes
        if (row := _markdown_row(outcome)) is not None
    ]
    table = (
        [
            "| Metric | Added | Removed | Net | Total |",
            "| --- | ---: | ---: | ---: | ---: |",
            *rows,
        ]
        if rows
        else ["No metric changed."]
    )
    added = [
        f"- `{outcome.spec.name}` `{occurrence}`"
        for outcome in verdict.worsened
        if outcome.result is not None
        for occurrence in outcome.result.added_occurrences
    ]
    alongside = [f"- changed alongside: `{path}`" for path in verdict.strict.alongside]
    head = ["### tingle", "", summary, ""]
    opening = (
        ["", f"<details><summary>Added ({len(added)})</summary>", ""] if added else []
    )
    closing = ["", "</details>"] if added else []
    frame = [*head, *table, *opening, *closing]
    room = COMMENT_ROOM - _size([*frame, *_strict_markdown(verdict.strict, [])])
    # the additions keep at most half, so neither list starves the other
    alongside = _fitted(alongside, room - min(_size(added), room // 2))
    strict = _strict_markdown(verdict.strict, alongside)
    added = _fitted(added, COMMENT_ROOM - _size([*frame, *strict]))
    lines = [*head, *strict, *table, *opening, *added, *closing]
    return "\n".join(lines) + "\n"


def _size(lines: list[str]) -> int:
    """Characters the lines take once each ends in a newline.

    Returns:
        The sum of each line's length plus one.
    """
    return sum(len(line) + 1 for line in lines)


def _fitted(items: list[str], room: int) -> list[str]:
    """Keep the leading items that fit in `room` characters; count the rest.

    With no room even for the count, nothing is kept: the headers around
    the list already carry its size.

    Returns:
        `items` unchanged when they fit; else the leading items and a final `…and N
        more` line, or an empty list.
    """
    if _size(items) <= room:
        return items
    room -= len(f"- …and {len(items)} more") + 1
    if room < 0:
        return []
    kept: list[str] = []
    for item in items:
        room -= len(item) + 1
        if room < 0:
            break
        kept.append(item)
    return [*kept, f"- …and {len(items) - len(kept)} more"]


def _strict_markdown(strict: StrictVerdict, alongside: list[str]) -> list[str]:
    lines = [strict.skipped, ""] if strict.skipped else []
    if not strict.failed:
        return lines
    loosened = [f"- `{item.subject}`: {item.change}" for item in strict.loosened]
    return [*lines, *loosened, *alongside, ""]


def _markdown_row(outcome: DiffOutcome) -> str | None:
    """One table row, or None for a metric the branch left alone.

    Returns:
        The markdown row. An errored metric shows `error` in the net cell.
    """
    name = outcome.spec.name
    if (result := outcome.result) is None:
        return f"| {name} | | | error | |"
    if not (result.net or result.added or result.removed):
        return None
    removed = "" if result.removed is None else result.removed
    total = "" if outcome.total is None else outcome.total.value
    return (
        f"| {name} | {_signed(result.added)} | {removed}"
        f" | {_signed(result.net)} | {total} |"
    )


def _signed(number: int | None) -> str:
    if number is None:
        return ""
    return f"{number:+d}" if number else "0"


def check_annotations(
    report: DiffReport, verdict: CheckVerdict, *, cwd: Path
) -> list[str]:
    """One GitHub workflow command per occurrence a worsened metric added.

    An error when the policy failed the branch, a warning when it let the branch
    pass. Occurrence paths are relative to the config root and annotations
    to the workspace, so each path is rebased onto `cwd`.

    Returns:
        The `::error` or `::warning` commands, then the commands for the strict verdict.
    """
    level = "error" if verdict.over_policy else "warning"
    lines: list[str] = []
    for outcome in verdict.worsened:
        if (result := outcome.result) is None:  # pragma: no cover - never worsened
            continue
        name = outcome.spec.name
        title = _command_property(f"tingle: {name}")
        for occurrence in result.added_occurrences:
            path = os.path.relpath(report.root / occurrence.path, cwd)
            where = f"file={_command_property(path)}"
            if occurrence.line is not None:
                where += f",line={occurrence.line}"
            message = f"{name} +1"
            if occurrence.note is not None:
                message += f": {occurrence.note}"
            lines.append(f"::{level} {where},title={title}::{_command_data(message)}")
    return lines + _strict_annotations(verdict.strict)


def _strict_annotations(strict: StrictVerdict) -> list[str]:
    """Annotate the run itself: loosening sits on no line a metric found.

    Returns:
        One warning when strict was skipped, one error when it failed, else nothing.
    """
    title = _command_property("tingle: strict")
    if strict.skipped:
        return [f"::warning title={title}::{_command_data(strict.skipped)}"]
    if strict.failed:
        reason = f"check failed: {_strict_reason(strict)}"
        return [f"::error title={title}::{_command_data(reason)}"]
    return []


def _command_data(text: str) -> str:
    """Escape a workflow command's message, so a newline cannot end it early.

    Returns:
        The text with `%`, carriage return and newline percent-encoded.
    """
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _command_property(text: str) -> str:
    """Escape a workflow command property, where `:` and `,` are delimiters.

    Returns:
        The text escaped as message data, with `:` and `,` percent-encoded as well.
    """
    return _command_data(text).replace(":", "%3A").replace(",", "%2C")


def stat_json(report: RunReport) -> str:
    """Machine-readable run summary: values only, as the stat table.

    Returns:
        A JSON document with one entry per metric, without occurrences and details.
    """
    return _run_json(report, detailed=False)


def run_json(report: RunReport) -> str:
    """Machine-readable full run, occurrences and details included.

    Returns:
        A JSON document with one entry per metric, with occurrences and details.
    """
    return _run_json(report, detailed=True)


def stat_diff_json(report: DiffReport) -> str:
    """Machine-readable branch diff summary: values only.

    Returns:
        A JSON document with the added, removed, net and total values of each metric.
    """
    return json.dumps(_diff_payload(report, detailed=False), indent=2)


def diff_json(report: DiffReport) -> str:
    """Machine-readable branch diff, occurrences and details included.

    Returns:
        A JSON document with the values, occurrences and details of each metric.
    """
    return json.dumps(_diff_payload(report, detailed=True), indent=2)


def check_json(report: DiffReport, verdict: CheckVerdict) -> str:
    """Render the full branch diff, plus the verdict `check` reached on it.

    Returns:
        The diff JSON with a `check` object: policy, failed, net total, judged count,
        worsened names and the strict verdict.
    """
    payload = _diff_payload(report, detailed=True)
    payload["check"] = {
        "policy": verdict.policy.value,
        "failed": verdict.failed,
        "net_total": verdict.net_total,
        "judged": verdict.judged,
        "worsened": [outcome.spec.name for outcome in verdict.worsened],
        "strict": {
            "loosened": [
                {"subject": item.subject, "change": item.change}
                for item in verdict.strict.loosened
            ],
            "alongside": [path.as_posix() for path in verdict.strict.alongside],
            "skipped": verdict.strict.skipped,
        },
    }
    return json.dumps(payload, indent=2)


def _run_json(report: RunReport, *, detailed: bool) -> str:
    return json.dumps(
        {
            "root": str(report.root),
            "config": str(report.source),
            "metrics": [
                {
                    "name": outcome.spec.name,
                    "type": outcome.spec.type,
                    "group": outcome.spec.group,
                    "description": outcome.spec.description,
                    "guide": outcome.guide,
                    "ranges": list(outcome.range_names),
                    "value": outcome.result.value if outcome.result else None,
                    **(_run_details(outcome) if detailed else {}),
                    "warnings": list(outcome.result.warnings) if outcome.result else [],
                    "error": outcome.error,
                }
                for outcome in report.outcomes
            ],
        },
        indent=2,
    )


def _diff_payload(report: DiffReport, *, detailed: bool) -> dict[str, Any]:
    return {
        "root": str(report.root),
        "config": str(report.source),
        "base": report.base_ref,
        "merge_base": report.merge_base,
        "metrics": [
            {
                "name": outcome.spec.name,
                "type": outcome.spec.type,
                "group": outcome.spec.group,
                "description": outcome.spec.description,
                "guide": outcome.guide,
                "ranges": list(outcome.range_names),
                **_diff_values(outcome),
                **(_diff_details(outcome) if detailed else {}),
                "total": outcome.total.value if outcome.total else None,
                "warnings": list(outcome.result.warnings) if outcome.result else [],
                "error": outcome.error,
            }
            for outcome in report.outcomes
        ],
        "skipped": list(report.skipped),
    }


def _run_details(outcome: MetricOutcome) -> dict[str, Any]:
    result = outcome.result
    return {
        "details": dict(result.details) if result else {},
        "occurrences": _occurrences_json(result.occurrences if result else ()),
    }


def _diff_values(outcome: DiffOutcome) -> dict[str, Any]:
    if (result := outcome.result) is None:
        return {"added": None, "removed": None, "net": None}
    return {"added": result.added, "removed": result.removed, "net": result.net}


def _diff_details(outcome: DiffOutcome) -> dict[str, Any]:
    if (result := outcome.result) is None:
        return {"details": {}, "added_occurrences": [], "removed_occurrences": []}
    return {
        "details": dict(result.details),
        "added_occurrences": _occurrences_json(result.added_occurrences),
        "removed_occurrences": _occurrences_json(result.removed_occurrences),
    }


def cobertura(report: RunReport) -> tuple[str, list[str]]:
    """Cobertura XML where every located occurrence is an uncovered line.

    The format is line-based, so only metrics with line-located
    occurrences contribute; the second return value names the excluded
    metrics.

    Consumers (GitLab MR widgets, Jenkins, diff-cover) then annotate the
    occurrence lines as "uncovered", i.e. carrying debt.

    Returns:
        The XML document, and the names of the metrics left out.
    """
    excluded: list[str] = []
    packages = etree.Element("packages")
    total_lines = 0
    for outcome in report.outcomes:
        if outcome.result is None:
            continue
        if not (
            located := [o for o in outcome.result.occurrences if o.line is not None]
        ):
            if outcome.result.occurrences or outcome.result.value:
                excluded.append(outcome.spec.name)
            continue
        total_lines += _cobertura_package(packages, outcome.spec.name, located=located)

    root = etree.Element(
        "coverage",
        {
            "version": "tingle",
            "timestamp": "0",
            "lines-valid": str(total_lines),
            "lines-covered": "0",
            "line-rate": "0",
        },
    )
    sources = etree.SubElement(root, "sources")
    etree.SubElement(sources, "source").text = str(report.root)
    root.append(packages)
    # lxml writes a declaration only into bytes
    xml = etree.tostring(root, encoding="utf-8", xml_declaration=True)
    return xml.decode(), excluded


def _cobertura_package(
    packages: etree._Element, name: str, *, located: list[Occurrence]
) -> int:
    package = etree.SubElement(packages, "package", {"name": name, "line-rate": "0"})
    classes = etree.SubElement(package, "classes")
    by_file: dict[str, set[int]] = {}
    for occurrence in located:
        if occurrence.line is not None:
            by_file.setdefault(occurrence.path, set()).add(occurrence.line)
    total = 0
    for path in sorted(by_file):
        cls = etree.SubElement(
            classes, "class", {"name": path, "filename": path, "line-rate": "0"}
        )
        etree.SubElement(cls, "methods")
        lines = etree.SubElement(cls, "lines")
        for line in sorted(by_file[path]):
            etree.SubElement(lines, "line", {"number": str(line), "hits": "0"})
        total += len(by_file[path])
    return total


def _occurrences_json(occurrences: tuple[Occurrence, ...]) -> list[dict[str, Any]]:
    return [
        {"file": occurrence.path, "line": occurrence.line, "note": occurrence.note}
        for occurrence in occurrences
    ]


def _added_cell(added: int | None) -> str:
    if added is None:
        return ""
    return f"[red]+{added}[/]" if added > 0 else "0"


def _removed_cell(removed: int | None) -> str:
    if removed is None:
        return ""
    return f"[green]-{removed}[/]" if removed > 0 else "0"


def _net_cell(net: int) -> str:
    if net > 0:
        return f"[red]+{net}[/]"
    if net < 0:
        return f"[green]{net}[/]"
    return "0"


def template_toml(entry: LibraryEntry) -> str:
    """Head a template's `[[metrics]]` entry with where it came from.

    The entry is what a reader pastes in place of `base` to stop following
    the template -- so a mixin, which is not a whole metric, says what is
    still missing rather than being printed as if it were ready to use.

    Returns:
        The template's path as a comment, a comment on the keys a mixin lacks, then the
        entry's TOML.
    """
    missing = [key for key in ("name", "type") if key not in entry.table]
    notes = [f"# {entry.path}"]
    if missing:
        notes.append(f"# a mixin: add {' and '.join(missing)} of your own")
    return "\n".join([*notes, entry.toml])
