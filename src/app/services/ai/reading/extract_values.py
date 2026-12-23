"""AI-first value extraction for ANY lab report layout (Anthropic Claude), with a deterministic safety net.

The AI only *reads* values: it maps each printed test to a catalog code and copies the number.
Guards:
- Input text is de-identified first (no names, phones, emails, IDs).
- A value is accepted only if the same number appears in the source text (no invented numbers).
- The code must exist in the analyte catalog; unknown tests are dropped.
- Status, ranges, trends and the report layout are still decided by the rules engine and template.
Without an Anthropic key the regex parser does the job alone.
"""

import hashlib
import logging
import re
import threading
from collections import Counter, OrderedDict
from collections.abc import Iterable
from functools import lru_cache

from pydantic import BaseModel, ConfigDict

from app.services.ai.monitoring import usage
from app.services.ai.providers.client import ChatClient, call_json
from app.services.extraction.deidentify import deidentify
from app.services.extraction.normalize import match_code
from app.services.extraction.parser import ParsedRow, parse_number, parse_range
from app.services.rules.catalog import load_catalog
from app.services.timing import note

log = logging.getLogger(__name__)
MAX_CHARS = 12000
EXTRACT_PROMPT_VERSION = "3"  # 3: leaves out tests that are not in the catalog (they were dropped anyway)
# 2: skips tests the built-in parser already read (much shorter output)
_CACHE_SIZE = 64
# Same de-identified text + same skip list + same model → same reading; re-uploading a report does not
# call the AI again. In memory only (holds test names and numbers, never names or IDs).
_cache: OrderedDict[str, "_Out"] = OrderedDict()
_cache_lock = threading.Lock()
_NUM = re.compile(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:[.,]\d+)?")


class _Item(BaseModel):
    model_config = ConfigDict(extra="ignore")
    test: str
    code: str | None = None
    value: str
    unit: str = ""
    low: str = ""
    high: str = ""


class _Out(BaseModel):
    model_config = ConfigDict(extra="ignore")
    results: list[_Item]


@lru_cache(maxsize=1)
def _catalog_list() -> str:
    return "; ".join(f"{a.code}={a.displayName}" for a in load_catalog().analytes)


def _system() -> str:
    return (
        "You read the text of a medical laboratory report and extract the test results. "
        'Return ONLY JSON: {"results":[{"test":str,"code":str|null,"value":str,'
        '"unit":str,"low":str,"high":str}]}. '
        "Rules: copy each value exactly as printed (do not calculate, convert, round or guess); "
        "set code to the matching code from this list; leave out a test that clearly matches none of them, "
        "and use null only when you are unsure; "
        "low/high are the reference range printed for that test (empty string if none); "
        "for one-sided ranges like '<200' put 200 in high; skip anything that is not a test result "
        "(names, ages, dates, addresses, doctors, comments). If a test appears twice, return it once.\n"
        f"Codes: {_catalog_list()}"
    )


def numbers_in(text: str) -> set[float]:
    out: set[float] = set()
    for m in _NUM.finditer(text):
        v = parse_number(m.group(0))
        if v is not None:
            out.add(round(v, 4))
    return out


def _cache_key(client: ChatClient, skip: list[str], clean: str) -> str:
    model = str(getattr(client, "model", type(client).__name__))
    raw = "\x1f".join([EXTRACT_PROMPT_VERSION, model, ",".join(skip), clean])
    return hashlib.sha256(raw.encode()).hexdigest()


def _user_message(skip: list[str], clean: str) -> str:
    if not skip:
        return clean
    # The parser's values always win, so the AI only needs to report what it did not read.
    return (
        f"Already read, do NOT return these codes: {', '.join(skip)}. "
        "Return only the other test results (an empty list if there are none).\n\n" + clean
    )


def _read(client: ChatClient, skip: list[str], clean: str) -> "_Out | None":
    key = _cache_key(client, skip, clean)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            log.info("ai.extract.cache_hit")
            note(ai_extract_cache="hit")
            return hit
    res = call_json(
        client,
        [{"role": "system", "content": _system()}, {"role": "user", "content": _user_message(skip, clean)}],
        _Out,
    )
    usage.record("extract", None, res)
    if not isinstance(res.value, _Out):
        log.warning("ai.extract_failed", extra={"outcome": res.outcome, "latency_ms": res.latency_ms})
        note(ai_extract_ms=res.latency_ms, ai_extract_error=res.error or res.outcome)
        return None
    log.info("ai.extract.call", extra={"latency_ms": res.latency_ms, "skipped_codes": len(skip)})
    note(ai_extract_cache="miss", ai_extract_ms=res.latency_ms, ai_extract_skipped_codes=len(skip))
    with _cache_lock:
        _cache[key] = res.value
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return res.value


def ai_extract(
    client: ChatClient, text: str, patient_name: str | None, already: Iterable[str] = ()
) -> list[tuple[ParsedRow, str]]:
    """Returns (row, analyte code) pairs that passed every guard.

    `already`: codes the built-in parser read; the AI is told to skip them (their values win anyway).
    """
    clean = deidentify(text, patient_name)[:MAX_CHARS]
    if not clean.strip():
        return []
    skip = sorted(set(already))
    value = _read(client, skip, clean)
    if value is None:
        return []
    codes = load_catalog().by_code()
    seen_numbers = numbers_in(clean)
    out: list[tuple[ParsedRow, str]] = []
    dropped: Counter[str] = Counter()  # reason → count; reasons only, never names or values
    for it in value.results:
        code = (it.code or "").strip().upper() or None
        if code not in codes:
            code = match_code(it.test)
        raw = it.value.strip()
        censored = raw[:1] in "<>"
        val = parse_number(raw.lstrip("<>= "))
        if code is None:
            dropped["not_in_catalog"] += 1
            continue
        if val is None:
            dropped["not_a_number"] += 1
            continue
        if round(val, 4) not in seen_numbers:
            dropped["number_not_in_report"] += 1  # never accept a number the report does not print
            continue
        if code in skip:
            dropped["already_read_by_parser"] += 1  # the parser's value wins anyway
            continue
        lo = parse_number(it.low) if it.low.strip() else None
        hi = parse_number(it.high) if it.high.strip() else None
        if lo is not None and hi is not None and lo >= hi:
            lo, hi = parse_range(f"{it.low}-{it.high}")[:2]
        out.append(
            (
                ParsedRow(
                    raw_name=it.test[:120] or codes[code].displayName,
                    value=None if censored else val,
                    value_text=raw if censored else None,
                    unit=it.unit.strip() or None,
                    ref_low=lo,
                    ref_high=hi,
                    warnings=["ai_structured"],
                ),
                code,
            )
        )
    # returned=0 with skipped codes: the parser already read every test the AI found (nothing to keep/drop).
    log.info(
        "ai.extract",
        extra={"returned": len(value.results), "skipped_codes": len(skip), "kept": len(out),
               "dropped": sum(dropped.values()), "why": dict(dropped)},
    )  # fmt: skip
    note(ai_extract_returned=len(value.results), ai_extract_kept=len(out), ai_extract_dropped=dict(dropped))
    return out
