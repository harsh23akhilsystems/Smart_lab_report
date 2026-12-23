"""Dev-only AI inspector, when no calls are in memory (server restarted or reloaded since the report was
generated): rebuild each request body from the report's saved data, and show the saved advice as the
response.

The prompts are deterministic (same input, prompt version and settings → same body), so a rebuilt
request is the body that was sent, as long as the prompt version and settings are unchanged. The raw API
response is not kept anywhere, so the response box shows the saved advice for that part, after the
checks, and says so. Nothing is stored or logged here, and no AI call is made.
"""

from typing import Any

from pydantic import BaseModel

from app.models import Report
from app.services.ai.advice.prompts.consultation import PROMPT_VERSION, build_messages
from app.services.ai.advice.schemas import NESTED_PART_KEYS, ConsultationOutput
from app.services.ai.evaluation import llm_judge
from app.services.rules.models import RulesResult

NOTE = (
    "Rebuilt from the saved report: the raw API response is kept in server memory only and the server "
    "has restarted since this advice was written. Shown below is the saved advice for this part, after "
    "validation and the safety checks. Press “Regenerate advice” to record the raw responses."
)


REJECTED_NOTE = (
    "Request rebuilt exactly from the saved report. The AI answered, but the evaluation decided {decision}, "
    "so the patient sees the reviewed fallback text instead. Rejected AI text is never saved, so this raw "
    "response cannot be shown after a server restart; the judge's reasons are in the last call (Judge). "
    "Press “Regenerate advice” to record the raw responses in memory."
)


def _body(client: Any, messages: list[dict[str, str]]) -> dict[str, Any]:
    build = getattr(client, "request_body", None)
    return build(messages) if callable(build) else {"messages": messages}


def _part_output(saved: dict[str, Any], part: type[BaseModel], codes: list[str] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in part.model_fields:
        parent = NESTED_PART_KEYS.get(key)
        if parent:
            out[key] = (saved.get(parent) or {}).get(key)
        elif key == "diet":
            out[key] = {k: v for k, v in (saved.get("diet") or {}).items() if k not in NESTED_PART_KEYS}
        elif key == "parameterExplanations" and codes:  # explanations split over two requests
            out[key] = [e for e in saved.get(key) or [] if e.get("code") in codes]
        else:
            out[key] = saved.get(key)
    return out


def rebuilt_calls(db: Any, report: Report) -> list[dict[str, Any]]:
    """Inspector entries rebuilt from saved data, or [] when the report has no AI advice to rebuild."""
    from app.services.ai.advice.service import (
        _advice_jobs,
        active_consultation,
        consultation_input_for,
        default_client,
    )

    cons = active_consultation(db, report.id)
    if cons is None or report.rules_snapshot is None:
        return []
    # Fallback text with an evaluation = the AI did write advice, but the checks rejected it (fail closed):
    # its requests are still rebuilt; the rejected text itself is never saved, so it cannot be shown.
    rejected = cons.is_fallback
    if rejected and cons.evaluation is None:
        return []  # the AI was off or failed: no AI call to show
    stale = cons.prompt_version != PROMPT_VERSION
    inp = consultation_input_for(report, RulesResult.model_validate(report.rules_snapshot))
    client = default_client("consultation")
    judge = default_client("judge")
    calls: list[dict[str, Any]] = []
    note = NOTE + (
        f" Note: this advice was written with prompt version {cons.prompt_version}; the request shown uses "
        f"the current version {PROMPT_VERSION}, so it may differ from the one sent."
        if stale
        else ""
    )
    for part, codes in _advice_jobs(inp):
        calls.append(
            {
                "purpose": "consultation",
                "part": part.__name__,
                "outcome": "rebuilt",
                "latency_ms": 0,
                "at": None,
                "attempts": [
                    {
                        "request": _body(client, build_messages(inp, part, codes)),
                        "response": {"note": REJECTED_NOTE.format(decision=cons.evaluation_decision)}
                        if rejected
                        else {"note": note, "saved_advice": _part_output(cons.output, part, codes)},
                        "error": None,
                    }
                ],
            }
        )
    if cons.evaluation is not None:
        judge_request: dict[str, Any] = (
            {
                "note": "The judge was sent the rejected advice, which is never saved, "
                "so this request cannot be rebuilt."
            }
            if rejected
            else _body(
                judge,
                llm_judge.build_messages(inp, ConsultationOutput.model_validate(cons.output).patient_view()),
            )
        )
        calls.append(
            {
                "purpose": "judge",
                "part": None,
                "outcome": "rebuilt",
                "latency_ms": 0,
                "at": None,
                "attempts": [
                    {
                        "request": judge_request,
                        "response": {
                            "note": NOTE.replace("saved advice for this part", "saved evaluation"),
                            "decision": cons.evaluation_decision,
                            "saved_evaluation": cons.evaluation,
                        },
                        "error": None,
                    }
                ],
            }
        )
    return calls
