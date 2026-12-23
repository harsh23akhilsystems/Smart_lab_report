"""Medicine guard: strip medicine names and doses from patient-facing text. ai-consultation.md §6.

Also runnable as a scanner over static content:
    uv run python -m app.services.ai.safety.guard --scan content/fallbacks src/app/i18n \
        src/app/data/analytes.json
"""

import json
import logging
import re
import sys
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path
from typing import TypeVar

from app.services.ai.advice.schemas import DietCard, Nutrient, PatientAdvice

log = logging.getLogger(__name__)
T = TypeVar("T")

BLOCKLIST_PATH = Path(__file__).resolve().parents[3] / "data" / "medicine_blocklist.txt"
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


# Body physiology, not a medicine: "insulin resistance" explains HbA1c and glucose results. "Insulin" alone,
# or with a dose, stays blocked.
_PHYSIOLOGY = re.compile(r"\binsulin\s+(?:resistance|sensitivity)\b", re.I)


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
    if _blocklist().search(_PHYSIOLOGY.sub(" ", text)) or _DOSE.search(text):
        return True
    return bool(_FREQ.search(text) and _GENERIC_PRODUCT.search(text))


# "drops" as a verb is not a product: "if your sugar drops", "haemoglobin drops after", "drops too low".
_DROPS_VERB = re.compile(
    r"\b(?:it|level|levels|sugar|glucose|value|count|pressure|energy|haemoglobin|hemoglobin|weight|"
    r"temperature|oxygen|potassium|sodium|tsh|hb)\s+(?:often\s+|suddenly\s+)?drops\b"
    r"|\bdrops\s+(?:too|to|below|under|after|when|if|by|quickly|sharply|suddenly|slowly|further|low|very)\b",
    re.I,
)


def mentions_product(text: str) -> bool:
    return bool(_GENERIC_PRODUCT.search(_DROPS_VERB.sub(" ", text)))


def clean_text(text: str) -> tuple[str | None, bool]:
    """Returns (cleaned text or None to drop, triggered)."""
    if has_medicine(text):
        return None, True
    if mentions_product(text):
        return SAFE_SUPPLEMENT_SENTENCE, True
    return text, False


def _safe(*texts: str) -> bool:
    """No medicine, dose or product word in any of the texts."""
    return not any(has_medicine(t) or mentions_product(t) for t in texts)


class _Guard:
    """Cleans patient-facing advice and records the field path of every removed or replaced text."""

    def __init__(self) -> None:
        self.hits: list[str] = []

    def text(self, text: str, path: str) -> str:
        """A single text: medicine/dose → "" (static text is shown); product word → safe sentence."""
        if has_medicine(text):
            self.hits.append(path)
            return ""
        if mentions_product(text):
            self.hits.append(path)
            return SAFE_SUPPLEMENT_SENTENCE
        return text

    def items(self, texts: list[str], path: str, *, allow_generic: bool = False) -> list[str]:
        """List items are dropped (allow_generic: may mention supplements generically, never by name)."""
        out = []
        for i, t in enumerate(texts):
            if has_medicine(t) or (not allow_generic and mentions_product(t)):
                self.hits.append(f"{path}[{i}]")
                continue
            out.append(t)
        return out

    def keep(
        self,
        objs: list[T],
        path: str,
        texts: Callable[[T], tuple[str, ...]],
        then: Callable[[T, str], None] | None = None,
    ) -> list[T]:
        """Drops whole objects with any unsafe text; `then` cleans the kept ones further."""
        kept = []
        for i, obj in enumerate(objs):
            at = f"{path}[{i}]"
            if not _safe(*texts(obj)):
                self.hits.append(at)
                continue
            if then is not None:
                then(obj, at)
            kept.append(obj)
        return kept


def guard_advice(advice: PatientAdvice) -> tuple[PatientAdvice, list[str]]:
    """Apply the guard to every patient-facing string. Returns (clean advice, triggered field paths).

    - Medicine name / dose anywhere → that string is removed (list items dropped; single texts
      blanked so the template falls back to static text for that slot).
    - Generic product words ("supplement", "tablet") without a name → single texts are replaced
      with SAFE_SUPPLEMENT_SENTENCE; list items are dropped. Questions for the doctor may mention
      supplements generically (asking the doctor is the safe behaviour).
    """
    g = _Guard()
    a = advice.model_copy(deep=True)

    for i, pe in enumerate(a.parameterExplanations):
        base = f"parameterExplanations[{i}]"
        pe.whatItIs = g.text(pe.whatItIs, f"{base}.whatItIs")
        pe.impact = g.text(pe.impact, f"{base}.impact")
        pe.commonCauses = g.items(pe.commonCauses, f"{base}.commonCauses")
        pe.doctorQuestions = g.items(pe.doctorQuestions, f"{base}.doctorQuestions", allow_generic=True)
    a.weightManagement.summary = g.text(a.weightManagement.summary, "weightManagement.summary")
    a.weightManagement.tips = g.items(a.weightManagement.tips, "weightManagement.tips")

    a.diet.principles = g.keep(a.diet.principles, "diet.principles", lambda p: (p.title, p.detail))
    for i, m in enumerate(a.diet.sampleDayPlan):
        base = f"diet.sampleDayPlan[{i}]"
        m.items = g.items(m.items, f"{base}.items")
        m.dishes = g.keep(m.dishes, f"{base}.dishes", lambda d: (d.name, d.note))
        if m.dishes:
            m.items = [d.name for d in m.dishes]

    def card_foods(c: DietCard, at: str) -> None:
        c.foods = g.items(c.foods, f"{at}.foods")

    def nutrient_foods(n: Nutrient, at: str) -> None:
        n.foodSources = g.items(n.foodSources, f"{at}.foodSources")

    a.dietCards = g.keep(a.dietCards, "dietCards", lambda c: (c.title, c.why, c.swapFrom), card_foods)
    a.nutrients = g.keep(a.nutrients, "nutrients", lambda n: (n.nutrient, n.why), nutrient_foods)
    a.eat = g.keep(a.eat, "eat", lambda f: (f.item, f.reason))
    a.avoid = g.keep(a.avoid, "avoid", lambda f: (f.item, f.reason))
    a.lifestyle = g.keep(a.lifestyle, "lifestyle", lambda tip: (tip.tip,))

    if g.hits:
        log.warning("ai.guard_triggered", extra={"paths": g.hits})
    return a, g.hits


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
        print("usage: python -m app.services.ai.safety.guard --scan PATH [PATH...]")
        sys.exit(2)
    found = scan_paths(args[1:])
    for f, s in found:
        print(f"{f}: {s}")
    print(f"{len(found)} hit(s)")
    sys.exit(1 if found else 0)
