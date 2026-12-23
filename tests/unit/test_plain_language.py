"""Plain writing in the patient report (rules taken from the unslop writing checks).

The fixed text (interface strings, fallback advice, test descriptions) must not use filler, hype words or generic
encouragement, and the AI prompt must ask for the same.
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from app.services.ai.advice.prompts.consultation import SYSTEM_PROMPT

ROOT = Path(__file__).resolve().parents[2]

# Phrases that make advice read as machine-written and tell the patient nothing.
BANNED = re.compile(
    r"\b(journey|empower\w*|holistic|crucial|vital|unlock\w*|game-changer|boost\w*|optimal|delve\w*"
    r"|it(?: is|'s) important to|keep up the good work|keep up your healthy habits|in conclusion"
    r"|healthy choices|balanced lifestyle|worth watching)\b",
    re.IGNORECASE,
)


def _strings(obj: Any) -> Iterator[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _patient_text() -> Iterator[tuple[str, str]]:
    yield from (("en.json", s) for s in _strings(json.loads((ROOT / "src/app/i18n/en.json").read_text())))
    fallback = json.loads((ROOT / "content/fallbacks/consultation.json").read_text())
    fallback.pop("_comment", None)
    yield from (("fallback", s) for s in _strings(fallback))
    catalog = json.loads((ROOT / "src/app/data/analytes.json").read_text())
    for a in catalog["analytes"] if isinstance(catalog, dict) else catalog:
        for key in ("staticDescription", "staticImpactHigh", "staticImpactLow"):
            yield from ((f"analytes:{a['code']}", s) for s in _strings(a.get(key)))


def test_fixed_report_text_has_no_filler_or_hype() -> None:
    hits = [
        f"{src}: {m.group(0)!r} in {text[:80]!r}"
        for src, text in _patient_text()
        if (m := BANNED.search(text))
    ]
    assert not hits, "\n".join(hits)


def test_ai_prompt_asks_for_plain_writing() -> None:
    assert "Write plainly" in SYSTEM_PROMPT and "generic encouragement" in SYSTEM_PROMPT
    assert (
        "may help" in SYSTEM_PROMPT and "discuss with your doctor" in SYSTEM_PROMPT
    )  # cautious wording kept
