"""Current and previous results from ONE uploaded document. See docs/specs/extraction-pipeline.md §4a.

Two layouts carry history:
1. A table with a previous-result column ("Test | Now | Before | Normal range"). The earlier value
   is dated from a "Previous test <date>" label when the report prints one.
2. Several reports merged into one file, each with its own test/collection date. For each test the
   newest dated result is current; older ones become previous results.

Deterministic, local only. Nothing here is sent to the AI.
"""

from dataclasses import dataclass, field
from datetime import date

from app.services.extraction.normalize import normalize_rows
from app.services.extraction.parser import (
    ParsedRow,
    date_label_lines,
    find_previous_date,
    find_sample_date,
    parse_lines,
)


@dataclass
class PreviousPoint:
    code: str
    row: ParsedRow  # name, unit and range of the matching current row
    value: float
    sample_date: date | None


@dataclass
class DocumentResults:
    current: dict[str, tuple[ParsedRow, date | None]] = field(default_factory=dict)
    previous: list[PreviousPoint] = field(default_factory=list)
    sample_date: date | None = None  # date of the newest test in the document


def _segments(lines: list[str]) -> list[tuple[date | None, list[str]]]:
    labels = date_label_lines(lines)
    if len({d for _, d in labels}) < 2:
        return [(find_sample_date("\n".join(lines)), lines)]
    starts = [i for i, _ in labels]
    out: list[tuple[date | None, list[str]]] = []
    for k, (i, d) in enumerate(labels):
        lo = 0 if k == 0 else i
        hi = starts[k + 1] if k + 1 < len(starts) else len(lines)
        out.append((d, lines[lo:hi]))
    return out


def _rows(lines: list[str]) -> list[tuple[ParsedRow, str]]:
    parsed = [r for _, r in parse_lines([(ln, None) for ln in lines]) if r is not None]
    return [(r, c) for r, c in normalize_rows(parsed) if c]


def read_document(lines: list[str]) -> DocumentResults:
    res = DocumentResults()
    found: dict[str, list[tuple[date | None, ParsedRow]]] = {}
    prev_date = find_previous_date("\n".join(lines))
    for seg_date, seg_lines in _segments(lines):
        seen: set[str] = set()
        for row, code in _rows(seg_lines):
            if code in seen:
                continue
            seen.add(code)
            found.setdefault(code, []).append((seg_date, row))

    dated = [d for items in found.values() for d, _ in items if d is not None]
    res.sample_date = max(dated) if dated else None
    for code, items in found.items():
        items.sort(key=lambda x: x[0] or date.min, reverse=True)
        (cur_date, cur), older = items[0], items[1:]
        res.current[code] = (cur, cur_date)
        points: dict[date | None, float] = {}
        for d, row in older:
            if row.value is not None:
                points.setdefault(d, row.value)
        if cur.prev_value is not None:  # "Before" column next to the current value
            points.setdefault(prev_date, cur.prev_value)
        for d, v in points.items():
            if d is not None and cur_date is not None and d >= cur_date:
                continue  # never let a "previous" point sit on or after the current test
            res.previous.append(PreviousPoint(code=code, row=cur, value=v, sample_date=d))
    return res
