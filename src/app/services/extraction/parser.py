"""Turn report text lines into candidate result rows. See docs/specs/extraction-pipeline.md §4.

Deliberately tolerant: anything doubtful is shown to the user in wizard step 4, never silently trusted.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime

_DASHES = str.maketrans({"–": "-", "—": "-", "‐": "-", "−": "-", "＜": "<", "＞": ">"})

_N = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:[.,]\d+)?"  # 2,50,000 · 4,000 · 12.5 · 12,5
_NUM = re.compile(rf"(?<![\w.\-/])(?P<cmp>[<>]=?\s?)?(?P<num>{_N})(?![\w.+]|/\d)")
_RANGE = re.compile(rf"(?<![\d.,])(?P<lo>{_N})\s*(?:-|to)\s*(?P<hi>{_N})(?![\d])", re.I)
# A number directly followed by "- <number>" is the low end of a range, not a result.
_RANGE_AHEAD = re.compile(rf"\s*(?:-|to)\s*(?P<hi>{_N})(?![\d])", re.I)
# Numbers that belong to a test name: "Vitamin D 25 OH", "25 Hydroxy Vitamin D".
_NAME_NUMBER = re.compile(r"\s*-?\s*(?:oh|hydroxy|\(oh\))\b", re.I)
# Several or labelled reference ranges ("M 13-17 F 12-15", "Insufficiency: 20-30"): ambiguous,
# so the report range is ignored and the catalog range (by age/sex) is used instead.
_TIERED = re.compile(
    r"\b(males?|females?|men|women|adults?|child(ren)?|insufficien\w*|deficien\w*|sufficien\w*|"
    r"desirable|optimal|borderline|pre-?diabet\w*|diabet\w*|toxic\w*|risk)\b|\b[MF]\s*[:\-]?\s*\d",
    re.I,
)
_HPF = re.compile(r"^\s*/\s*(hpf|lpf)\b", re.I)
_ONE_SIDED = re.compile(
    r"(?P<op><=|>=|<|>|≤|≥|up\s*to|upto|less\s+than|more\s+than|below|above)\s*(?P<n>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)",
    re.I,
)
_FLAG_AFTER = re.compile(r"^\s*(?P<f>H|L|HIGH|LOW|High|Low|\*+|↑|↓)(?=\s|$)")
_FLAG_TAIL = re.compile(r"\s+(H|L|High|Low|HIGH|LOW|\*+|↑|↓)$")
_UNIT = re.compile(r"^[A-Za-zµμ%/^0-9.\*\-²³()]+(?:\s?/\s?[A-Za-z0-9.²³]+)?(?:\s(?:mm|m²|m2|hr|hour)\b)?")
_UNIT_HINT = re.compile(r"[/%^]|^(fl|pg|ratio|ph|iu|u|mmol|meq|mg|g|gm|ng|pg|µg|ug)$", re.I)
_QUAL = re.compile(
    r"^(?P<name>[A-Za-z][A-Za-z0-9 .,()/\-]*?)\s*[:\-]?\s+"
    r"(?P<val>nil|absent|negative|trace|traces|positive|present|not detected|detected|normal|"
    r"\+{1,4}|[1-4]\+)(?!\S)",
    re.I,
)
_NOISE = re.compile(
    r"^(page\s*\d+|test(\s+name)?|investigation|parameters?|results?|reference|bio\.?\s*ref|method|"
    r"sample|specimen|report(ed)?|collected|received|registered|patient|name|age|sex|gender|"
    r"ref\.?\s*by|referred|dr\.?|doctor|lab(\s*no|\s*id)?|barcode|end of report|interpretation|note|"
    r"comments?|uhid|mobile|phone|email|address|printed|authori[sz]ed|signature|pin\s*code)\b",
    re.I,
)
_DATE_LABEL = re.compile(
    r"(collected|collection|sample|drawn|specimen|test\s*date|date\s*of\s*test|tested\s*on|"
    r"report\s*date)\s*(date|on|time|date\s*&\s*time)?\s*[:\-]?\s*",
    re.I,
)
# "Previous test 07 Mar 2026", "Earlier report date: 07/03/2026", "Last test on ..."
_PREV_DATE_LABEL = re.compile(
    r"\b(previous|earlier|last|prior|old)\s*(test|report|sample|result|visit)s?\s*"
    r"(date|on|done\s*on)?\s*[:\-]?\s*",
    re.I,
)
_PREV_WORD = re.compile(r"\b(previous|earlier|last|prior|old|before)\b", re.I)
# Table header of a report that prints this test's previous result in its own column:
# "Test  Now  Before  Normal range", "Investigation  Result  Previous result  Ref. range".
_HEADER = re.compile(r"^\s*(tests?(\s+name)?|investigations?|parameters?|analytes?)\b(?!\s*date)", re.I)
_PREV_COLUMN = re.compile(
    r"\b(before|previous|prev\.?|earlier|last\s+(result|value|test|report)|old\s+(result|value))\b",
    re.I,
)
_DATES = [
    (re.compile(r"(?<!\d)(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})(?!\d)"), "ymd"),  # 2026-03-07, 2026/3/7
    (re.compile(r"(?<!\d)(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})(?!\d)"), "dmy"),
    (re.compile(r"(?<!\d)(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2})(?!\d)"), "dmy2"),  # 12/03/26
    (re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?[\s\-/]+([A-Za-z]{3,9})[\s\-/,]+(\d{4})"), "dMy"),
    (re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})"), "Mdy"),  # Mar 12, 2026
]


@dataclass
class ParsedRow:
    raw_name: str
    value: float | None = None
    value_text: str | None = None
    unit: str | None = None
    ref_low: float | None = None
    ref_high: float | None = None
    ref_text: str | None = None
    flag: str | None = None
    low_confidence: bool = False
    warnings: list[str] = field(default_factory=list)
    # Same test's earlier result, when the report prints it in a "Before"/"Previous" column.
    prev_value: float | None = None


def parse_number(s: str) -> float | None:
    s = s.strip()
    if re.fullmatch(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?", s) and not s.startswith("0,"):
        s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _letters(s: str) -> int:
    return sum(c.isalpha() for c in s)


def _clean_name(name: str) -> str:
    name = _FLAG_TAIL.sub("", name.strip())
    name = re.sub(r"[\s:.\-]+$", "", name)
    return re.sub(r"\s{2,}", " ", name).strip()


def parse_range(rest: str) -> tuple[float | None, float | None, str | None, str]:
    ranges = list(_RANGE.finditer(rest))
    if len(ranges) > 1 or (ranges and _TIERED.search(rest)):
        # Ambiguous (sex-split or tiered) → no report range; the catalog range is used.
        for m in reversed(ranges):
            rest = rest[: m.start()] + " " + rest[m.end() :]
        return None, None, None, rest
    if ranges:
        m = ranges[0]
        lo, hi = parse_number(m.group("lo")), parse_number(m.group("hi"))
        if lo is not None and hi is not None and lo < hi:
            return lo, hi, m.group(0), rest[: m.start()] + " " + rest[m.end() :]
    m2 = _ONE_SIDED.search(rest)
    if m2 and not _TIERED.search(rest):
        op, n = m2.group("op").lower().replace(" ", ""), parse_number(m2.group("n"))
        if n is None:
            return None, None, None, rest
        rest2 = rest[: m2.start()] + " " + rest[m2.end() :]
        if op in ("<", "<=", "≤", "upto", "lessthan", "below"):
            return None, n, m2.group(0), rest2
        return n, None, m2.group(0), rest2
    return None, None, None, rest


def _parse_unit(rest: str) -> str | None:
    rest = rest.strip()
    m = _UNIT.match(rest)
    if not m:
        return None
    u = m.group(0).strip().rstrip(".")
    if not u or len(u) > 20 or not (_letters(u) or "%" in u):
        return None
    if not (_UNIT_HINT.search(u) or len(u) <= 6):
        return None
    return u


def table_header(line: str) -> bool | None:
    """None = not a table header. True = header with a previous-result column. False = plain header."""
    s = line.strip()
    if not _HEADER.match(s) or _NUM.search(s):
        return None
    return bool(_PREV_COLUMN.search(s))


def _previous_value(rest: str) -> float | None:
    """The previous-result column: the first standalone number left once the unit and range are
    removed. Numbers in brackets are absolute counts (e.g. "62.0 % (4.25) 56.2 %"), not results."""
    rest = re.sub(r"\([^)]*\)", " ", rest)
    for m in _NUM.finditer(rest):
        if m.group("cmp"):
            continue
        return parse_number(m.group("num"))
    return None


# OCR words below this confidence (0-100) mark the row "check this value".
LOW_OCR_CONFIDENCE = 60


def _low_confidence(confidence: float | None) -> bool:
    return confidence is not None and confidence < LOW_OCR_CONFIDENCE


def _microscopy_row(
    before: str, m: re.Match[str], ahead: re.Match[str], confidence: float | None
) -> ParsedRow | None:
    """Microscopy given as a range ("Pus cells 2-4 /hpf"): kept as text, the upper end gives the status."""
    name = _clean_name(before)
    if _letters(name) < 2:
        return None
    return ParsedRow(
        raw_name=name,
        value=parse_number(ahead.group("hi")),
        value_text=f"{m.group('num')}-{ahead.group('hi')}",
        unit="/hpf",
        low_confidence=_low_confidence(confidence),
    )


def _fill_range_and_unit(
    row: ParsedRow, s: str, m: re.Match[str], pre: re.Match[str] | None, rest: str
) -> str:
    """Reference range and unit, printed after the value or (pre) before it. Returns the unparsed tail."""
    lo, hi, rtext, rest = parse_range(rest)
    if rtext is None and pre is not None:
        lo, hi, rtext, between = parse_range(s[pre.start() : m.start()])
        row.unit = _parse_unit(between)
    row.ref_low, row.ref_high, row.ref_text = lo, hi, rtext
    row.unit = row.unit or _parse_unit(rest)
    if row.unit is None and rtext:
        row.unit = _parse_unit(rest.replace(rtext, ""))  # some layouts print the unit after the range
    return rest


def _value_row(
    s: str, m: re.Match[str], pre: re.Match[str] | None, *, compare: bool, confidence: float | None
) -> ParsedRow | None:
    """The result row for the value `m` (None when the text before it is not a test name)."""
    name = _clean_name(s[: m.start()] if pre is None else s[: pre.start()])
    if _letters(name) < 2:
        return None
    value = parse_number(m.group("num"))
    if value is None:
        return None
    row = ParsedRow(raw_name=name, value=value)
    if m.group("cmp"):
        row.value_text = (m.group("cmp") + m.group("num")).replace(" ", "")
        row.warnings.append("censored_value")
    rest = s[m.end() :]
    fm = _FLAG_AFTER.match(rest)
    if fm:
        row.flag = fm.group("f")
        rest = rest[fm.end() :]
    rest = _fill_range_and_unit(row, s, m, pre, rest)
    if compare:
        tail = rest.strip()
        if row.unit and tail.startswith(row.unit):
            tail = tail[len(row.unit) :]
        row.prev_value = _previous_value(tail)
    row.low_confidence = _low_confidence(confidence)
    return row


def parse_line(line: str, confidence: float | None = None, *, compare: bool = False) -> ParsedRow | None:
    """One report line → a result row, or None for non-result lines.

    compare=True: the line belongs to a table with a previous-result column (see table_header).
    """
    s = line.translate(_DASHES).strip()
    if len(s) < 3 or _letters(s) < 2 or _NOISE.match(s):
        return None

    pre: re.Match[str] | None = None  # a range printed before the value ("Hb 13-17 g/dL 14.2")
    for m in _NUM.finditer(s):
        before, after = s[: m.start()], s[m.end() :]
        if before.count("(") > before.count(")"):
            continue  # number inside the test name, e.g. "Vitamin D (25-OH)"
        if _NAME_NUMBER.match(after) and not m.group("cmp"):
            continue  # "Vitamin D 25 OH 12 ng/mL": 25 is part of the name
        ahead = _RANGE_AHEAD.match(after)
        if ahead and not m.group("cmp"):
            if _HPF.match(after[ahead.end() :]):
                micro = _microscopy_row(before, m, ahead, confidence)
                if micro is not None:
                    return micro
            if pre is None and _letters(_clean_name(before)) >= 2:
                pre = m
            continue  # low end of a range, not the result
        row = _value_row(s, m, pre, compare=compare, confidence=confidence)
        if row is not None:
            return row

    q = _QUAL.match(s)
    if q:
        return ParsedRow(
            raw_name=_clean_name(q.group("name")),
            value_text=q.group("val").strip(),
            low_confidence=_low_confidence(confidence),
        )
    return None


def has_number(line: str) -> bool:
    return bool(re.search(r"\d", line)) and _letters(line) >= 2


def _line_before(text: str, pos: int) -> str:
    return text[text.rfind("\n", 0, pos) + 1 : pos]


def find_sample_date(text: str) -> date | None:
    """Date of THIS test (collection / test date). Labels about an earlier test are skipped."""
    for m in _DATE_LABEL.finditer(text):
        if _PREV_WORD.search(_line_before(text, m.start())):
            continue  # "Previous test date: ..."
        d = _first_date(text[m.end() : m.end() + 40])
        if d:
            return d
    return None


def find_previous_date(text: str) -> date | None:
    """Date of the earlier test whose results a report prints next to the current ones."""
    for m in _PREV_DATE_LABEL.finditer(text):
        d = _first_date(text[m.end() : m.end() + 40])
        if d:
            return d
    return None


def date_label_lines(lines: list[str]) -> list[tuple[int, date]]:
    """(line index, date) of every current-test date label, e.g. one per report in a merged PDF."""
    out = []
    for i, ln in enumerate(lines):
        m = _DATE_LABEL.search(ln)
        if m and not _PREV_WORD.search(ln[: m.start()]):
            d = _first_date(ln[m.end() :] + " " + (lines[i + 1] if i + 1 < len(lines) else ""))
            if d:
                out.append((i, d))
    return out


def _dmy_text(day: str, month: str, year: str) -> date:
    return datetime.strptime(f"{day} {month[:3].title()} {year}", "%d %b %Y").date()


# How each date pattern in _DATES becomes a date (raises ValueError for impossible dates).
_DATE_BUILDERS: dict[str, Callable[[re.Match[str]], date]] = {
    "dmy": lambda m: date(int(m.group(3)), int(m.group(2)), int(m.group(1))),
    "dmy2": lambda m: date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))),
    "ymd": lambda m: date(int(m.group(1)), int(m.group(2)), int(m.group(3))),
    "dMy": lambda m: _dmy_text(m.group(1), m.group(2), m.group(3)),
    "Mdy": lambda m: _dmy_text(m.group(2), m.group(1), m.group(3)),
}


def _first_date(s: str) -> date | None:
    best: tuple[int, date] | None = None  # the earliest date in the text wins
    for rx, kind in _DATES:
        for m in rx.finditer(s):
            try:
                d = _DATE_BUILDERS[kind](m)
            except ValueError:
                continue
            if best is None or m.start() < best[0]:
                best = (m.start(), d)
            break
    return best[1] if best else None


def parse_lines(
    lines: list[tuple[str, float | None]],
) -> list[tuple[int, ParsedRow | None]]:
    """parse_line over a whole document, remembering whether the current table has a
    previous-result column. Returns (line index, row or None) for every line."""
    compare = False
    out: list[tuple[int, ParsedRow | None]] = []
    for i, (ln, conf) in enumerate(lines):
        h = table_header(ln)
        if h is not None:
            compare = h
            out.append((i, None))
            continue
        out.append((i, parse_line(ln, conf, compare=compare)))
    return out
