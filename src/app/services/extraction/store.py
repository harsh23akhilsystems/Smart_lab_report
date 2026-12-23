"""Save the values read from one uploaded file as unconfirmed results (step-by-step wizard).

Only the results are kept: the uploaded file itself is read in memory and never stored. The wizard shows
the rows for the user to check before the report is generated, so every row is saved with confirmed=False.
Values printed in a "previous result" column become earlier results (trends).
"""

from datetime import date

from app.core.db import Session
from app.models import LabResult, Report, ResultSource
from app.services.extraction.parser import ParsedRow
from app.services.extraction.pipeline import ExtractionResult


def _unconfirmed(
    report: Report,
    code: str | None,
    row: ParsedRow,
    *,
    value: float | None,
    sample_date: date | None,
    source: str,
    is_current: bool,
    order: int,
    previous_column: bool = False,
) -> LabResult:
    """previous_column: the value came from a "Before"/"Previous" column (no text value, no warnings)."""
    return LabResult(
        report_id=report.id,
        analyte_code=code,
        raw_name=row.raw_name[:160],
        value=value,
        value_text=None if previous_column else row.value_text,
        unit=row.unit,
        ref_low=row.ref_low,
        ref_high=row.ref_high,
        ref_text=row.ref_text,
        sample_date=sample_date,
        source=ResultSource(source),
        confirmed=False,
        is_current=is_current,
        low_confidence=row.low_confidence,
        warnings=[] if previous_column else row.warnings,
        row_order=order,
    )


def save_extracted(
    db: Session,
    report: Report,
    res: ExtractionResult,
    ai_rows: list[tuple[ParsedRow, str]],
    order: int,
    *,
    is_current: bool,
    sample_date: date | None,
) -> tuple[int, int]:
    """Adds the file's rows (parser rows, then AI rows for tests the parser missed).

    Returns (last row_order used, number of values found in the file).
    """
    sample_date = sample_date or res.sample_date
    found = {er.code for er in res.rows if er.code}
    items: list[tuple[ParsedRow, str | None, str]] = [(er.row, er.code, er.source) for er in res.rows]
    items += [(row, code, "ai_structured") for row, code in ai_rows if code not in found]
    for row, code, source in items:
        order += 1
        db.add(
            _unconfirmed(
                report, code, row,
                value=row.value, sample_date=sample_date, source=source,
                is_current=is_current, order=order,
            )
        )  # fmt: skip
    # Previous results printed next to the current ones ("Before" column) → trend data.
    if is_current:
        for er in res.rows:
            if er.code is None or er.row.prev_value is None:
                continue
            order += 1
            db.add(
                _unconfirmed(
                    report, er.code, er.row,
                    value=er.row.prev_value, sample_date=res.previous_date, source=er.source,
                    is_current=False, order=order, previous_column=True,
                )
            )  # fmt: skip
    return order, len(items)
