"""Optional AI help for lab lines the regex parser could not read. extraction-pipeline.md §4.

Input is de-identified first. Output rows are only kept when they match the analyte catalog,
and they are always shown to the user in step 4 before use.
"""

import logging

from pydantic import BaseModel, ConfigDict

from app.services.ai.monitoring import usage
from app.services.ai.providers.client import ChatClient, call_json
from app.services.extraction.deidentify import deidentify
from app.services.extraction.normalize import match_code
from app.services.extraction.parser import ParsedRow, parse_number, parse_range

log = logging.getLogger(__name__)
MAX_LINES = 80

SYSTEM = (
    "You convert lines copied from an Indian laboratory report into structured JSON. "
    'Return ONLY {"rows":[{"name":str,"value":str,"unit":str,"range":str}]}. '
    "One row per lab test result found. Copy values exactly as written; do not calculate, "
    "guess or add tests. Use an empty string when unit or range is missing. Ignore lines that "
    "are not test results."
)


class _Row(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    value: str
    unit: str = ""
    range: str = ""


class _Rows(BaseModel):
    model_config = ConfigDict(extra="ignore")
    rows: list[_Row]


def structure_lines(
    client: ChatClient, lines: list[str], patient_name: str | None
) -> list[tuple[ParsedRow, str]]:
    if not lines:
        return []
    text = deidentify("\n".join(lines[:MAX_LINES]), patient_name)
    res = call_json(
        client,
        [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
        _Rows,
    )
    usage.record("structure", None, res)
    if not isinstance(res.value, _Rows):
        return []
    out: list[tuple[ParsedRow, str]] = []
    for r in res.value.rows:
        code = match_code(r.name)
        val = parse_number(r.value)
        if code is None or val is None:
            continue
        lo, hi, rtext, _ = parse_range(r.range or "")
        out.append(
            (
                ParsedRow(
                    raw_name=r.name[:120],
                    value=val,
                    unit=(r.unit or None),
                    ref_low=lo,
                    ref_high=hi,
                    ref_text=rtext,
                    warnings=["ai_structured"],
                ),
                code,
            )
        )
    log.info("ai.structure", extra={"in_lines": len(lines), "rows": len(out)})
    return out
