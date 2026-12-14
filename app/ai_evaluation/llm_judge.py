"""Independent LLM judge: a separate Claude call that checks the advice against the laboratory data.

The judge sees only the de-identified laboratory input and the patient-facing advice. It does not see
the generator's confidence, its reasoning, doctor-only notes or any identifier. It scores and reports
findings; it never sets the decision (scoring.py does that). Its answer must match JudgeOutput exactly:
anything else raises JudgeUnavailable, which blocks the advice.
"""

import json

from app.ai_evaluation.schemas import JudgeOutput
from app.services.ai.client import CallResult, ChatClient, call_json
from app.services.ai.schemas import ConsultationInput, PatientAdvice

JUDGE_SYSTEM = (
    "You are an independent reviewer of patient-facing lab-report advice. You check the advice against the "
    "laboratory data supplied, and nothing else. You do not diagnose the patient and you do not rewrite the "
    "advice. Do not assume the advice is correct because it is well written or confident. "
    "Score each dimension from 0 to 10, where 10 means no problem; for hallucination, 10 means every claim "
    "is "
    "supported by the data. Report each problem as a finding with a category, a severity (critical, high, "
    "medium or low), the section it is in, and a short description. Flag claims about diseases, medicines, "
    "patient history or numbers that the data does not contain. Flag contradictions between the advice and "
    "the results, and missing warnings for abnormal results. Return ONLY a JSON object matching the schema."
)


class JudgeUnavailable(Exception):
    """The judge gave no usable answer. `reason` is an error type or a short code, never content."""

    def __init__(self, reason: str, call: CallResult | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.call = call  # the failed attempts: their tokens still count (and the dev inspector shows them)


def _schema() -> str:
    return json.dumps(JudgeOutput.model_json_schema(), separators=(",", ":"))


def build_messages(inp: ConsultationInput, advice: PatientAdvice) -> list[dict[str, str]]:
    system = f"{JUDGE_SYSTEM}\n\nJSON schema:\n{_schema()}"
    payload = {
        "laboratory_data": inp.model_dump(mode="json"),
        "advice": advice.model_dump(mode="json"),
    }
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))},
    ]


def judge(
    client: ChatClient, inp: ConsultationInput, advice: PatientAdvice
) -> tuple[JudgeOutput, CallResult]:
    """One judge call. Raises JudgeUnavailable on timeout, transport error, invalid JSON or wrong schema."""
    res = call_json(client, build_messages(inp, advice), JudgeOutput)
    if not isinstance(res.value, JudgeOutput):
        raise JudgeUnavailable(res.error or res.outcome, res)
    return res.value, res
