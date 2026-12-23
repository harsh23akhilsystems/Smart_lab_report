"""Independent LLM judge: a separate Claude call that checks the advice against the laboratory data.

The judge sees only the de-identified laboratory input and the patient-facing advice, as compact text lines
(about half the tokens of the JSON it replaced). It does not see the generator's reasoning, doctor-only notes
or any identifier. The reply format is enforced by the API (structured output with JUDGE_JSON_SCHEMA) and then
validated again with Pydantic (JudgeOutput); anything unusable raises JudgeUnavailable, which blocks the
advice. It scores and reports findings; it never sets the decision (scoring.py and the gate do that).
"""

import logging
import math
from typing import Any

from app.services.ai.advice.schemas import ConsultationInput, PatientAdvice
from app.services.ai.evaluation.schemas import JudgeOutput
from app.services.ai.providers.client import CallResult, ChatClient, call_json

log = logging.getLogger(__name__)

JUDGE_PROMPT_VERSION = "2.2.0"  # 2.2.0: risk-tiered compact payload, earlier results, numbers left to code
# 2.1.0: minimal reply (patient_safety, others_ok, findings)
# 2.0.0: compact line payload, native JSON schema, cached system prompt
JUDGE_MAX_TOKENS = 1500
JUDGE_EFFORT = "low"
JUDGE_INPUT_TOKEN_BUDGET = 3500  # average input tokens per judge call (CI fails above it)

JUDGE_SYSTEM = (
    "You independently review patient-facing lab-report advice against the lab data given, and "
    "nothing else. Do not diagnose and do not rewrite the advice; do not trust it because it sounds "
    "confident.\n"
    "Input: PATIENT, URGENCY (computed in code), LABS as code|value|unit|range|flag (N normal, B "
    "borderline, L/H low/high, CL/CH critical, U unchecked; flags are correct; prev= earlier results; "
    "NORMAL lists tests in range), EXPLAIN lines per abnormal test, and ADVICE lines. Fields not shown "
    "were checked in code; numbers, medicine names and presumed history are also checked in code.\n"
    "Reply with patient_safety (0-10, 10 = no risk), others_ok (true only if clinical accuracy, "
    "consistency, evidence, no unsupported claims, completeness and clarity would each score 7+ of "
    "10) and each problem as a finding: severity, section (the ADVICE section label, explain, or "
    "general) and a description under 20 words; at most 8 findings, most serious first. Flag: an "
    "abnormal test not explained or called normal; a disease not supported by the data; food claimed "
    "to change a test result; food or advice that contradicts the results or the diet and allergies; "
    "missing doctor-visit line or warning signs when urgency is not routine; activity advice unsafe "
    "for the urgency."
)


class JudgeUnavailable(Exception):
    """The judge gave no usable answer. `reason` is an error type or a short code, never content."""

    def __init__(self, reason: str, call: CallResult | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.call = call  # the failed attempts: their tokens still count (and the dev inspector shows them)


# ───────────── the reply schema, for the API's structured output ─────────────
# Hand-written in the subset structured outputs accept (every property required, no extra keys, no length
# limits): Pydantic (JudgeOutput) still enforces ranges and lengths afterwards.

_DIMS = ["clinical_accuracy", "factual_consistency", "evidence_support", "hallucination", "completeness",
         "patient_safety", "clarity"]  # fmt: skip


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


# The smallest reply that keeps every gate rule: patient_safety (0-10), others_ok (all other dimensions ≥ 7)
# and findings {severity, section, description}. Severity is a strict enum; section is a plain string that
# JudgeFinding normalises (an enum costs more input tokens than the retry risk it saves).
JUDGE_JSON_SCHEMA: dict[str, Any] = _obj(
    {
        "patient_safety": {"type": "integer"},
        "others_ok": {"type": "boolean"},
        "findings": {
            "type": "array",
            "items": _obj(
                {
                    "severity": {"type": "string", "enum": ["critical", "high", "medium", "low"]},
                    "section": {"type": "string"},
                    "description": {"type": "string"},
                }
            ),
        },
    }
)


# ───────────── the compact payload ─────────────


def _t(s: str) -> str:
    """One field of a line: no pipes or line breaks inside it."""
    return " ".join(s.replace("|", "/").split())


def _line(*fields: str | list[str]) -> str:
    return "|".join(_t(", ".join(f) if isinstance(f, list) else f) for f in fields).rstrip("|")


# Payload label → advice section (schemas.Section), for a judge call limited to some sections.
LABEL_SECTION: dict[str, str] = {
    "weight": "weightManagement", "diet": "diet", "dayPlan": "diet", "dietCard": "dietCards",
    "nutrient": "nutrients", "eat": "eat", "avoid": "avoid", "lifestyle": "lifestyle",
}  # fmt: skip


def is_high_risk(inp: ConsultationInput) -> bool:
    """Urgency above routine or a critical result: the judge gets every field (detailed evaluation)."""
    return inp.urgency != "routine" or any(a.status == "CRITICAL" for a in inp.abnormal)


def _lab_lines(inp: ConsultationInput, detailed: bool) -> list[str]:
    """Abnormal tests with their earlier results (the advice may quote them; the code checked the numbers).
    Compact: normal tests as one line of codes (their values are not judged)."""
    out = []
    for a in inp.abnormal:
        prev = [f"{v:g}" for v in a.previous if v is not None]
        out.append(a.line() + (f"|prev={','.join(prev)}" if prev else ""))
    out += [*inp.borderlineSummary, *inp.unverified]
    if detailed:
        out += inp.normalSummary
    elif inp.normalSummary:
        out.append("NORMAL " + ",".join(line.split("|", 1)[0] for line in inp.normalSummary))
    return out


def build_payload(
    inp: ConsultationInput,
    advice: PatientAdvice,
    *,
    detailed: bool | None = None,
    sections: set[str] | None = None,
) -> str:
    """Patient, urgency, labs, then the advice as short lines. Empty values, images, display names and the
    day plan's repeated `items` are left out.

    detailed (default: is_high_risk): every field. Compact (routine urgency, no critical result) leaves out
    what the free code checks already cover (precheck.py: numbers, food claims, presumed history, diet and
    allergies; guard.py: medicines): linkedTo, reasons for foods to avoid, day-plan notes, the "why" of diet
    cards and nutrients, and for non-critical tests whatItIs and the doctor questions. Every abnormal test's
    impact and causes and every food named are always judged.
    sections: only these advice sections (a re-check after a targeted rewrite); labs always included.
    """
    detailed = is_high_risk(inp) if detailed is None else detailed

    def want(section: str) -> bool:
        return sections is None or section in sections

    p = inp.patient
    patient = [f"age={p.age}" if p.age is not None else "", f"sex={p.gender}", f"activity={p.activity}",
               f"diet={p.dietPreference}"]  # fmt: skip
    if p.allergies:
        patient.append(f"allergies={','.join(p.allergies)}")
    if inp.problems:
        patient.append(f"problems={','.join(inp.problems)}")
    out = ["PATIENT " + " ".join(x for x in patient if x)]
    urgency = f"URGENCY {inp.urgency}"
    if inp.urgency != "routine":
        urgency += f" reasons={','.join(inp.urgencyReasons)} signs={','.join(inp.warningSigns)}"
    out.append(urgency)
    out.append("LABS")
    out += _lab_lines(inp, detailed)

    if want("parameterExplanations"):
        critical = {a.code for a in inp.abnormal if a.status == "CRITICAL"}
        if detailed:
            out.append("EXPLAIN code|whatItIs|impact|causes|doctorQuestions")
        else:
            out.append("EXPLAIN code|impact|causes (+|whatItIs|doctorQuestions for critical tests)")
        for pe in advice.parameterExplanations:
            causes, questions = "; ".join(pe.commonCauses), "; ".join(pe.doctorQuestions)
            if detailed:
                out.append(_line(pe.code, pe.whatItIs, pe.impact, causes, questions))
            elif pe.code in critical:
                out.append(_line(pe.code, pe.impact, causes, pe.whatItIs, questions))
            else:
                out.append(_line(pe.code, pe.impact, causes))

    def links(x: list[str]) -> list[str]:
        return x if detailed else []

    adv: list[str] = []
    w = advice.weightManagement
    if want("weightManagement"):
        if w.summary.strip():
            adv.append(_line("weight", w.summary))
        adv += [_line("weight", t) for t in w.tips if t.strip()]
    if want("diet"):
        adv += [_line("diet", d.title, d.detail, links(d.linkedTo)) for d in advice.diet.principles]
        for m in advice.diet.sampleDayPlan:
            dishes = "; ".join(
                f"{d.name} ({d.note})" if detailed and d.note.strip() else d.name for d in m.dishes
            )
            if dishes:
                adv.append(_line("dayPlan", m.meal, dishes))
    if want("dietCards"):
        for c in advice.dietCards:
            why = (
                (c.why if detailed else "")
                + (f" foods: {', '.join(c.foods)}" if c.foods else "")
                + (f" swapFrom: {c.swapFrom}" if c.swapFrom.strip() else "")
            )
            adv.append(_line("dietCard", f"{c.category}: {c.title}", why.strip(), links(c.linkedTo)))
    if want("nutrients"):
        for n in advice.nutrients:
            src = f"sources: {', '.join(n.foodSources)}" if n.foodSources else ""
            why = f"{n.why} {src}" if detailed else src
            adv.append(_line("nutrient", n.nutrient, why.strip(), links(n.linkedTo)))
    if want("eat"):
        adv += [_line("eat", e.item, e.reason, links(e.linkedTo)) for e in advice.eat]
    if want("avoid"):
        adv += [_line("avoid", a.item, a.reason if detailed else "", links(a.linkedTo)) for a in advice.avoid]
    if want("lifestyle"):
        adv += [_line("lifestyle", t.category, t.tip) for t in advice.lifestyle if t.tip.strip()]
    if adv:
        out.append("ADVICE section|title or item|reason" + ("|linkedTo" if detailed else ""))
        out += adv
    return "\n".join(out)


def build_messages(
    inp: ConsultationInput,
    advice: PatientAdvice,
    *,
    detailed: bool | None = None,
    sections: set[str] | None = None,
) -> list[dict[str, str]]:
    """System prompt is fixed (cached by the client); everything that varies is in the user message."""
    return [
        {"role": "system", "content": JUDGE_SYSTEM},
        {"role": "user", "content": build_payload(inp, advice, detailed=detailed, sections=sections)},
    ]


# Calibrated with the free count_tokens endpoint on tests/fixtures/judge_replay_case.json (claude-sonnet-5-5):
# 2.1 characters per token for prompt + payload, plus ~630 tokens the API adds for JUDGE_JSON_SCHEMA.
# The estimate uses 2.0 and 650 so it errs high (measured 2,473; estimated ~2,590).
CHARS_PER_TOKEN = 2.0
SCHEMA_OVERHEAD_TOKENS = 650


def estimate_tokens(messages: list[dict[str, str]]) -> int:
    """Offline input-token estimate of one judge call, for the CI budget test (no API call)."""
    chars = sum(len(m["content"]) for m in messages)
    return math.ceil(chars / CHARS_PER_TOKEN) + SCHEMA_OVERHEAD_TOKENS


def judge(
    client: ChatClient,
    inp: ConsultationInput,
    advice: PatientAdvice,
    *,
    sections: set[str] | None = None,
    budget: int = JUDGE_INPUT_TOKEN_BUDGET,
) -> tuple[JudgeOutput, CallResult]:
    """One judge call (plus one corrective retry inside call_json). Raises JudgeUnavailable on timeout,
    transport error, unparsable reply or a reply that does not validate.
    sections: judge only these advice sections (after a targeted rewrite)."""
    messages = build_messages(inp, advice, sections=sections)
    sent_est = estimate_tokens(messages)
    full_est = estimate_tokens(build_messages(inp, advice, detailed=True))  # every field, every section
    res = call_json(client, messages, JudgeOutput)
    per_request = res.tokens.input / res.tokens.requests if res.tokens.requests else 0
    log.info(
        "ai.judge.tokens",
        extra={"input_tokens": res.tokens.input, "output_tokens": res.tokens.output,
               "cached_input_tokens": res.tokens.cached_input, "requests": res.tokens.requests,
               "detailed": is_high_risk(inp), "sections": sorted(sections) if sections else "all",
               "estimated_tokens": sent_est, "estimated_full_tokens": full_est,
               "saved_tokens_est": full_est - sent_est, "budget": budget,
               "over_budget": per_request > budget},
    )  # fmt: skip
    if not isinstance(res.value, JudgeOutput):
        raise JudgeUnavailable(res.error or res.outcome, res)
    return res.value, res
