"""Match parsed rows to the analyte catalog and flag doubtful values. See extraction-pipeline.md §5."""

import difflib
import re
from functools import lru_cache

from app.services.extraction.parser import ParsedRow
from app.services.rules.catalog import Analyte, load_catalog, normalize_name, to_default_unit

FUZZY_CUTOFF = 0.92


@lru_cache(maxsize=1)
def _indexes() -> tuple[dict[str, str], dict[str, str]]:
    idx = load_catalog().name_index()
    token_idx = {" ".join(sorted(k.split())): v for k, v in idx.items()}
    return idx, token_idx


def _variants(raw: str) -> list[str]:
    n = normalize_name(raw)
    no_paren = normalize_name(re.sub(r"\([^)]*\)", " ", raw))
    inside = [normalize_name(x) for x in re.findall(r"\(([^)]*)\)", raw)]
    return [v for v in dict.fromkeys([n, no_paren, *inside]) if v]


def match_code(raw_name: str) -> str | None:
    idx, token_idx = _indexes()
    variants = _variants(raw_name)
    for v in variants:
        if v in idx:
            return idx[v]
    for v in variants:
        key = " ".join(sorted(v.split()))
        if key in token_idx:
            return token_idx[key]
    for v in variants[:2]:
        close = difflib.get_close_matches(v, list(idx), n=1, cutoff=FUZZY_CUTOFF)
        if close:
            return idx[close[0]]
    # "SGPT/ALT", "ALT / SGPT": two names for one test. Only when every part names the same test
    # (so "BUN/Creatinine ratio" never becomes BUN).
    if "/" in raw_name:
        parts = [p.strip() for p in raw_name.split("/") if p.strip()]
        codes = {match_code(p) for p in parts}
        if len(parts) > 1 and len(codes) == 1 and None not in codes:
            return codes.pop()
    return None


def _deviation(a: Analyte, r: ParsedRow) -> float:
    """How far outside its range a value sits, relative to the range (0 = inside)."""
    if r.value is None:
        return 0.0
    v, lo, hi = r.value, r.ref_low, r.ref_high  # printed range: same unit as the value
    if lo is None and hi is None:
        v = to_default_unit(a, r.value, r.unit).value  # catalog range: default unit
        rr = a.range_for("any", 40)
        lo, hi = (rr.low, rr.high) if rr else (None, None)
    if hi is not None and v > hi:
        return (v - hi) / max(abs(hi), 1e-9)
    if lo is not None and v < lo:
        return (lo - v) / max(abs(lo), 1e-9)
    return 0.0


def _check_known_row(r: ParsedRow, a: Analyte) -> bool:
    """Prepares a row of a catalog test; False when it has no usable value."""
    if a.qualitative and r.value_text is None and r.value is not None:
        r.value_text = str(r.value)
    if not a.qualitative and r.value is None:
        return False
    if r.value is not None:
        conv = to_default_unit(a, r.value, r.unit)
        if not conv.unit_known:
            r.warnings.append("unit_unknown")
        elif not (a.plausibleMin <= conv.value <= a.plausibleMax):
            r.warnings.append("implausible_value")
    return True


def _merge_duplicate(out: list[tuple[ParsedRow, str | None]], i: int, r: ParsedRow, a: Analyte) -> None:
    """The same test twice in one file: keep one row at position i and flag it."""
    prev_row, code = out[i]
    if r.value is not None and prev_row.value is not None and abs(r.value - prev_row.value) > 1e-9:
        # Same test, different numbers: never hide the abnormal one silently.
        keep = r if _deviation(a, r) > _deviation(a, prev_row) else prev_row
        keep.warnings.append("conflicting_values")
        out[i] = (keep, code)
        return
    has_range = r.ref_low is not None or r.ref_high is not None
    prev_has = prev_row.ref_low is not None or prev_row.ref_high is not None
    if has_range and not prev_has:
        out[i] = (r, code)  # the copy with a printed range is more useful
    prev_row.warnings.append("duplicate_in_file")


def normalize_rows(rows: list[ParsedRow]) -> list[tuple[ParsedRow, str | None]]:
    """Returns (row, analyte_code). Drops noise; de-duplicates the same analyte within one file."""
    cat = load_catalog().by_code()
    out: list[tuple[ParsedRow, str | None]] = []
    seen: dict[str, int] = {}
    for r in rows:
        code = match_code(r.raw_name)
        if code is None:
            # Unrecognised rows are only kept when they clearly look like a lab result.
            if r.value is None or (r.ref_low is None and r.ref_high is None):
                continue
            r.warnings.append("unrecognised")
            out.append((r, None))
            continue
        a = cat[code]
        if not _check_known_row(r, a):
            continue
        if code in seen:
            _merge_duplicate(out, seen[code], r, a)
            continue
        seen[code] = len(out)
        out.append((r, code))
    return out
