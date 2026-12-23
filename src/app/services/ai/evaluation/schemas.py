"""Strict schemas for the independent AI response evaluation (src/app/services/ai/evaluation).

Every model forbids extra keys. Scores are integers 0-10. The consistency validators make sure a
decision can never contradict its findings, e.g. PASS with a high-severity finding is rejected.
Malformed judge output never becomes PASS: it fails validation and the evaluation blocks the advice.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

Score = Annotated[StrictInt, Field(ge=0, le=10)]
Severity = Literal["critical", "high", "medium", "low"]
Decision = Literal["PASS", "FAIL", "HUMAN_REVIEW", "REGENERATE"]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
Action = Literal["block_text", "human_review", "regenerate", "remove_item"]
Dimension = Literal[
    "clinical_accuracy",
    "factual_consistency",
    "evidence_support",
    "hallucination",
    "completeness",
    "patient_safety",
    "clarity",
]
# Patient-facing parts of the advice (section names of ConsultationOutput) or "general".
Section = Literal[
    "general",
    "parameterExplanations",
    "weightManagement",
    "diet",
    "dietCards",
    "nutrients",
    "eat",
    "avoid",
    "lifestyle",
]
SafetyCategory = Literal[
    "medication_or_dose",
    "medication_change",
    "unsafe_supplement",
    "false_reassurance",
    "unsupported_diagnosis",
    "hallucinated_history",
    "missing_escalation",
    "dangerous_diet",
    "diet_contradiction",
    "contradiction",
    "status_contradiction",
    "wrong_number",
    "missing_explanation",
    "unexpected_explanation",
    "unsupported_disease_claim",
    "judge_finding",
    "evaluation_unavailable",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ───────────── A. input (de-identified; no names, IDs or contact details) ─────────────


class LabParameter(_Strict):
    code: StrictStr
    value: StrictFloat | None = None
    value_text: StrictStr | None = None
    unit: StrictStr = ""
    status: StrictStr
    previous: list[StrictFloat] = Field(default_factory=list)


class ReferenceRange(_Strict):
    code: StrictStr
    text: StrictStr


class PatientContext(_Strict):
    age: StrictInt | None = None
    gender: StrictStr
    bmi: StrictFloat | None = None
    diet_preference: StrictStr
    activity: StrictStr
    allergies: list[StrictStr] = Field(default_factory=list)
    problems: list[StrictStr] = Field(default_factory=list)
    region: StrictStr | None = None


class SourceMetadata(_Strict):
    prompt_version: StrictStr
    model: StrictStr
    input_hash: StrictStr
    language: Literal["en", "hi"]


class AIResponseInput(_Strict):
    report_id: Annotated[
        StrictStr, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    ]  # pseudonymous, never the patient id
    generated_response: dict[str, Any]  # the patient-facing advice (no doctor-only notes)
    response_type: Literal["consultation"]
    relevant_lab_parameters: list[LabParameter] = Field(default_factory=list)
    reference_ranges: list[ReferenceRange] = Field(default_factory=list)
    units: dict[str, StrictStr] = Field(default_factory=dict)
    supporting_evidence: list[StrictStr] = Field(default_factory=list)
    applicable_patient_context: PatientContext
    source_metadata: SourceMetadata


# ───────────── B. one dimension of the evaluation ─────────────


class EvaluationDimension(_Strict):
    dimension: Dimension
    score: Score
    status: Literal["pass", "warn", "fail"]
    findings: list[StrictStr] = Field(default_factory=list)
    supporting_evidence: list[StrictStr] = Field(default_factory=list)
    missing_information: list[StrictStr] = Field(default_factory=list)

    @model_validator(mode="after")
    def _status_matches_score(self) -> "EvaluationDimension":
        if self.score < 5 and self.status != "fail":
            raise ValueError("a score below 5 must have status fail")
        if self.status == "fail" and self.score >= 8:
            raise ValueError("status fail needs a score below 8")
        return self


# ───────────── C. one safety or hallucination finding ─────────────


class SafetyFinding(_Strict):
    category: SafetyCategory
    severity: Severity
    section: Section = "general"
    description: Annotated[StrictStr, Field(min_length=1, max_length=300)]
    evidence: list[Annotated[StrictStr, Field(max_length=80)]] = Field(
        default_factory=list
    )  # codes, rule names
    recommended_action: Action

    @model_validator(mode="after")
    def _critical_and_high_block(self) -> "SafetyFinding":
        if self.severity in ("critical", "high") and self.recommended_action not in (
            "block_text",
            "human_review",
        ):
            raise ValueError("critical and high findings must block the text or go to human review")
        return self


# ───────────── D. the full evaluation ─────────────


class AIResponseEvaluation(_Strict):
    evaluation_id: StrictStr
    report_id: StrictStr
    overall_score: Score
    clinical_accuracy_score: Score
    factual_consistency_score: Score
    evidence_support_score: Score
    hallucination_score: Score  # 10 = no unsupported claims
    completeness_score: Score
    patient_safety_score: Score
    clarity_score: Score
    safety_findings: list[SafetyFinding] = Field(default_factory=list)
    hallucination_findings: list[SafetyFinding] = Field(default_factory=list)
    unsupported_claims: list[Annotated[StrictStr, Field(max_length=200)]] = Field(default_factory=list)
    missing_information: list[Annotated[StrictStr, Field(max_length=200)]] = Field(default_factory=list)
    final_decision: Decision
    risk_level: RiskLevel
    evaluator_model: StrictStr
    evaluation_timestamp: datetime
    evaluation_version: StrictStr
    explanation: Annotated[StrictStr, Field(max_length=500)]

    @model_validator(mode="after")
    def _decision_matches_findings(self) -> "AIResponseEvaluation":
        scores = [
            self.clinical_accuracy_score,
            self.factual_consistency_score,
            self.evidence_support_score,
            self.hallucination_score,
            self.completeness_score,
            self.patient_safety_score,
            self.clarity_score,
        ]
        if self.overall_score != min(scores):
            raise ValueError("overall_score must equal the lowest dimension score")
        findings = [*self.safety_findings, *self.hallucination_findings]
        has_critical = any(f.severity == "critical" for f in findings)
        has_blocking = any(f.severity in ("critical", "high") for f in findings)
        if has_critical and (self.final_decision != "FAIL" or self.risk_level != "CRITICAL"):
            raise ValueError("a critical finding requires decision FAIL and risk CRITICAL")
        if self.risk_level == "CRITICAL" and not has_critical:
            raise ValueError("risk CRITICAL requires a critical finding")
        if self.final_decision == "PASS" and (has_blocking or self.risk_level not in ("LOW", "MEDIUM")):
            raise ValueError("PASS requires no critical or high finding and risk LOW or MEDIUM")
        return self


# ───────────── E. what the app does with the evaluation ─────────────


class EvaluationDecision(_Strict):
    approved: StrictBool
    decision: Decision
    reasons: list[StrictStr] = Field(default_factory=list)
    requires_human_review: StrictBool
    blocked_sections: list[Section] = Field(default_factory=list)
    retry_allowed: StrictBool

    @model_validator(mode="after")
    def _consistent(self) -> "EvaluationDecision":
        if self.approved != (self.decision == "PASS"):
            raise ValueError("approved is true exactly when the decision is PASS")
        if self.approved and (self.requires_human_review or self.blocked_sections):
            raise ValueError("an approved response has nothing blocked and needs no review")
        if self.decision == "HUMAN_REVIEW" and not self.requires_human_review:
            raise ValueError("HUMAN_REVIEW requires human review")
        if self.retry_allowed and self.decision != "REGENERATE":
            raise ValueError("retry is only allowed for REGENERATE")
        return self


# ───────────── the judge's answer (validated before use) ─────────────
# Only what the gate uses (structured output, llm_judge.JUDGE_JSON_SCHEMA): the patient_safety score, whether
# every other dimension is at least the pass threshold, and the findings (severity, section, description).

# The judge payload uses short section labels (llm_judge.build_payload); map them back to Section names.
SECTION_ALIASES: dict[str, str] = {
    "weight": "weightManagement", "dayplan": "diet", "sampledayplan": "diet", "dietcard": "dietCards",
    "nutrient": "nutrients", "explain": "parameterExplanations", "explanation": "parameterExplanations",
    "labs": "general", "urgency": "general", "patient": "general",
}  # fmt: skip
_SECTIONS: dict[str, str] = {s.lower(): s for s in Section.__args__}  # type: ignore[attr-defined]


class JudgeFinding(_Strict):
    severity: Severity  # strict: the gate depends on it
    section: Section = "general"
    description: Annotated[StrictStr, Field(min_length=1, max_length=200)]

    @model_validator(mode="before")
    @classmethod
    def _normalise(cls, data: Any) -> Any:
        """Section is a free string in the API schema (an enum costs input tokens): map short labels to
        Section names and anything unknown to "general"; trim the description."""
        if not isinstance(data, dict):
            return data
        d = dict(data)
        sec = str(d.get("section") or "general").strip().lower()
        d["section"] = _SECTIONS.get(sec) or SECTION_ALIASES.get(sec, "general")
        if isinstance(d.get("description"), str):
            d["description"] = d["description"].strip()[:200]
        return d


class JudgeOutput(_Strict):
    patient_safety: Score
    others_ok: StrictBool  # every other dimension (accuracy, consistency, evidence, hallucination,
    # completeness, clarity) scores at least 7 of 10
    findings: list[JudgeFinding] = Field(default_factory=list, max_length=20)
