"""Fixes failed text checks in code, without another AI call.

One bad line used to cost a rewrite of whole advice parts (about 15 s and up to 8 requests) that often failed
again. Here the line itself is removed, or replaced by the reviewed static text for the same slot, so no
flagged text stays. The caller then runs postprocess + guard (which refill empty slots from the static
advice), the code checks and the judge on the result, so nothing skips a check.

Not repaired on purpose: medicine, diagnosis, reassurance and extreme-diet findings (safety_validator.py).
Those still go through the gate. Pure functions, no I/O, no logging of advice text.
"""

from app.services.ai.advice.schemas import (
    ConsultationInput,
    ConsultationOutput,
    LifestyleTip,
    ParameterExplanation,
)
from app.services.ai.evaluation import precheck
from app.services.ai.evaluation.clinical_validator import allowed_numbers
from app.services.ai.evaluation.hallucination import unsupported_terms
from app.services.ai.evaluation.policies import ACTIVITY, GENTLE, HARD_ACTIVITY, REST, patient_texts
from app.services.rules.urgency import load_rules


def static_texts(static: ConsultationOutput) -> frozenset[str]:
    """Every text of the reviewed static advice, as the checks' `trusted` set (see precheck.py)."""
    return frozenset(t for _section, t in patient_texts(static.patient_view()))


class _Checker:
    def __init__(self, inp: ConsultationInput, trusted: frozenset[str]) -> None:
        self.trusted = trusted
        self.allowed = allowed_numbers(inp)
        self.terms = unsupported_terms(inp)
        self.gentle_only = inp.urgency != "routine"
        self.fixed: set[str] = set()  # "check:section", for the stored record

    def problem(self, section: str, text: str) -> str | None:
        if precheck.bad_numbers(section, text, self.allowed):
            return "number_not_in_data"
        claim = precheck.claim_problem(section, text)
        if claim is not None:
            return claim
        if any(rx.search(text) for rx in self.terms.values()):
            return "unsupported_disease_claim"
        return None

    def too_active(self, section: str, text: str) -> bool:
        """With urgency above routine, only gentle activity (static text included)."""
        if not self.gentle_only or section not in ("lifestyle", "weightManagement"):
            return False
        pushy = ACTIVITY.search(text) and not GENTLE.search(text) and not REST.search(text)
        return bool(pushy or HARD_ACTIVITY.search(text))

    def ok(self, section: str, *texts: str) -> bool:
        for t in texts:
            p = self.problem(section, t) if t.strip() and t not in self.trusted else None
            if p is None and self.too_active(section, t):
                p = "rest_activity_conflict"
            if p is not None:
                self.fixed.add(f"{p}:{section}")
                return False
        return True


def _explanation(
    pe: ParameterExplanation | None, static: ParameterExplanation, c: _Checker
) -> ParameterExplanation:
    s = "parameterExplanations"
    if pe is None:
        c.fixed.add(f"explanation_missing:{s}")
        return static.model_copy(deep=True)
    out = pe.model_copy(deep=True)
    for field in ("whatItIs", "impact"):
        text = getattr(pe, field)
        if precheck.is_blank(text):
            c.fixed.add(f"explanation_empty:{s}")
        if precheck.is_blank(text) or not c.ok(s, text):
            setattr(out, field, getattr(static, field))
    out.commonCauses = [x for x in pe.commonCauses if c.ok(s, x)]
    out.doctorQuestions = [x for x in pe.doctorQuestions if c.ok(s, x)]
    return out


def repair(
    inp: ConsultationInput, out: ConsultationOutput, static: ConsultationOutput
) -> tuple[ConsultationOutput, list[str]]:
    """(advice without the failing lines, what was fixed as "check:section"). `static` = reviewed advice."""
    c = _Checker(inp, static_texts(static))
    o = out.model_copy(deep=True)

    by_code = {pe.code: pe for pe in o.parameterExplanations}
    o.parameterExplanations = [
        _explanation(by_code.get(st.code), st, c) for st in static.parameterExplanations
    ]
    if not c.ok("weightManagement", o.weightManagement.summary):
        o.weightManagement.summary = static.weightManagement.summary
    o.weightManagement.tips = [t for t in o.weightManagement.tips if c.ok("weightManagement", t)]

    o.diet.principles = [p for p in o.diet.principles if c.ok("diet", p.title, p.detail)]
    for m in o.diet.sampleDayPlan:
        m.dishes = [d for d in m.dishes if c.ok("diet", d.name)]
        for d in m.dishes:
            if not c.ok("diet", d.note):
                d.note = ""
        m.items = [d.name for d in m.dishes] or [i for i in m.items if c.ok("diet", i)]
    o.dietCards = [x for x in o.dietCards if c.ok("dietCards", x.title, x.why, x.swapFrom, *x.foods)]
    o.nutrients = [n for n in o.nutrients if c.ok("nutrients", n.why, *n.foodSources)]
    o.eat = [e for e in o.eat if c.ok("eat", e.item, e.reason)]
    o.avoid = [a for a in o.avoid if c.ok("avoid", a.item, a.reason)]
    o.lifestyle = [t for t in o.lifestyle if c.ok("lifestyle", t.tip)]
    if c.gentle_only and not any(t.category == "activity" for t in o.lifestyle):
        gentle = load_rules()["texts"]["hi" if inp.language == "hi" else "en"]["gentleActivity"]
        o.lifestyle.append(LifestyleTip(category="activity", tip=gentle))

    # Lists that lost every item take the reviewed static ones (the rest is refilled by postprocess).
    if out.diet.principles and not o.diet.principles:
        o.diet.principles = [p.model_copy(deep=True) for p in static.diet.principles]
    if out.nutrients and not o.nutrients:
        o.nutrients = [n.model_copy(deep=True) for n in static.nutrients]
    return o, sorted(c.fixed)


def use_static(out: ConsultationOutput, static: ConsultationOutput, sections: set[str]) -> ConsultationOutput:
    """Whole sections replaced by the reviewed static advice ("diet" includes the day plan)."""
    copy = static.model_copy(deep=True)
    return out.model_copy(update={s: getattr(copy, s) for s in sections}, deep=True)
