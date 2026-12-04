"""Medicine guard: strip medicine names and doses from patient-facing text. ai-consultation.md §6.

Also runnable as a scanner over static content:
    uv run python -m app.services.ai.guard --scan content/fallbacks app/i18n app/data/analytes.json
"""

import json
import logging
import re
import sys
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from app.services.ai.schemas import PatientAdvice

log = logging.getLogger(__name__)

BLOCKLIST_PATH = Path(__file__).resolve().parents[2] / "data" / "medicine_blocklist.txt"
SAFE_SUPPLEMENT_SENTENCE = "Discuss with your doctor whether you need any supplement."

_DOSE = re.compile(
    r"\b\d+(?:\.\d+)?\s?(?:mg|mcg|µg|μg|ug|iu|i\.u\.|units?|ml|tablets?|tabs?|capsules?|caps?|sachets?|"
    r"drops)\b"
    r"|\b\d{2,3}\s?k\b(?!\s*steps)"  # "60K" vitamin D (not "10k steps")
    r"|\b(?:dolo|crocin)\s?\d+",
    re.I,
)
_FREQ = re.compile(r"\b(once|twice|thrice|\d+\s*times?)\s+(a|per)\s+(day|week)\b", re.I)
_GENERIC_PRODUCT = re.compile(
    r"\b(supplements?|tablets?|capsules?|pills?|sachets?|injections?|syrups?|drops)\b"
    r"|गोली|गोलियां|गोलियाँ|कैप्सूल|इंजेक्शन|सिरप|सप्लीमेंट|टैबलेट",
    re.I,
)


@lru_cache(maxsize=1)
def _blocklist() -> re.Pattern[str]:
    terms = [
        ln.strip().lower()
        for ln in BLOCKLIST_PATH.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith("#")
    ]
    alt = "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{alt})(?![\w-])", re.I)


def has_medicine(text: str) -> bool:
    """True if the text names a medicine, or gives a dose/frequency of a product."""
    if _blocklist().search(text) or _DOSE.search(text):
        return True
    return bool(_FREQ.search(text) and _GENERIC_PRODUCT.search(text))


def mentions_product(text: str) -> bool:
    return bool(_GENERIC_PRODUCT.search(text))


def clean_text(text: str) -> tuple[str | None, bool]:
    """Returns (cleaned text or None to drop, triggered)."""
    if has_medicine(text):
        return None, True
    if mentions_product(text):
        return SAFE_SUPPLEMENT_SENTENCE, True
    return text, False


def guard_advice(advice: PatientAdvice) -> tuple[PatientAdvice, list[str]]:
    """Apply the guard to every patient-facing string. Returns (clean advice, triggered field paths).

    - Medicine name / dose anywhere → that string is removed (list items dropped; single texts
      blanked so the template falls back to static text for that slot).
    - Generic product words ("supplement", "tablet") without a name → single texts are replaced
      with SAFE_SUPPLEMENT_SENTENCE; list items are dropped. Questions for the doctor may mention
      supplements generically (asking the doctor is the safe behaviour).
    """
    hits: list[str] = []

    def one(text: str, path: str, *, allow_generic: bool = False) -> str:
        if has_medicine(text):
            hits.append(path)
            return ""
        if not allow_generic and mentions_product(text):
            hits.append(path)
            return SAFE_SUPPLEMENT_SENTENCE
        return text

    def items(texts: list[str], path: str, *, allow_generic: bool = False) -> list[str]:
        out = []
        for i, t in enumerate(texts):
            if has_medicine(t) or (not allow_generic and mentions_product(t)):
                hits.append(f"{path}[{i}]")
                continue
            out.append(t)
        return out

    def ok(*texts: str) -> bool:
        return not any(has_medicine(t) or mentions_product(t) for t in texts)

    a = advice.model_copy(deep=True)
    for i, pe in enumerate(a.parameterExplanations):
        base = f"parameterExplanations[{i}]"
        pe.whatItIs = one(pe.whatItIs, f"{base}.whatItIs")
        pe.impact = one(pe.impact, f"{base}.impact")
        pe.commonCauses = items(pe.commonCauses, f"{base}.commonCauses")
        pe.doctorQuestions = items(pe.doctorQuestions, f"{base}.doctorQuestions", allow_generic=True)
    a.weightManagement.summary = one(a.weightManagement.summary, "weightManagement.summary")
    a.weightManagement.tips = items(a.weightManagement.tips, "weightManagement.tips")

    kept_p = []
    for i, dp in enumerate(a.diet.principles):
        if ok(dp.title, dp.detail):
            kept_p.append(dp)
        else:
            hits.append(f"diet.principles[{i}]")
    a.diet.principles = kept_p
    for i, m in enumerate(a.diet.sampleDayPlan):
        m.items = items(m.items, f"diet.sampleDayPlan[{i}].items")
        kept_d = []
        for j, d in enumerate(m.dishes):
            if ok(d.name, d.note):
                kept_d.append(d)
            else:
                hits.append(f"diet.sampleDayPlan[{i}].dishes[{j}]")
        m.dishes = kept_d
        if m.dishes:
            m.items = [d.name for d in m.dishes]

    kept_c = []
    for i, c in enumerate(a.dietCards):
        if ok(c.title, c.why, c.swapFrom):
            c.foods = items(c.foods, f"dietCards[{i}].foods")
            kept_c.append(c)
        else:
            hits.append(f"dietCards[{i}]")
    a.dietCards = kept_c

    kept_n = []
    for i, n in enumerate(a.nutrients):
        if ok(n.nutrient, n.why):
            n.foodSources = items(n.foodSources, f"nutrients[{i}].foodSources")
            kept_n.append(n)
        else:
            hits.append(f"nutrients[{i}]")
    a.nutrients = kept_n

    for name in ("eat", "avoid"):
        kept = []
        for i, f in enumerate(getattr(a, name)):
            if ok(f.item, f.reason):
                kept.append(f)
            else:
                hits.append(f"{name}[{i}]")
        setattr(a, name, kept)

    kept_l = []
    for i, tip in enumerate(a.lifestyle):
        if ok(tip.tip):
            kept_l.append(tip)
        else:
            hits.append(f"lifestyle[{i}]")
    a.lifestyle = kept_l

    if hits:
        log.warning("ai.guard_triggered", extra={"paths": hits})
    return a, hits


def _strings(obj: object) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k not in ("synonyms", "unitAliases", "code") and not str(k).startswith("_"):
                yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def scan_paths(paths: list[str]) -> list[tuple[str, str]]:
    hits = []
    for p in paths:
        root = Path(p)
        files = [root] if root.is_file() else sorted(root.rglob("*.json"))
        for f in files:
            for s in _strings(json.loads(f.read_text(encoding="utf-8"))):
                # Reviewed static text may mention supplements generically; names/doses never.
                if has_medicine(s):
                    hits.append((str(f), s))
    return hits


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] != "--scan":
        print("usage: python -m app.services.ai.guard --scan PATH [PATH...]")
        sys.exit(2)
    found = scan_paths(args[1:])
    for f, s in found:
        print(f"{f}: {s}")
    print(f"{len(found)} hit(s)")
    sys.exit(1 if found else 0)
