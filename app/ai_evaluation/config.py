"""Evaluation settings. Thresholds are configurable; the safety gates in scoring.py never depend on them."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings

EVAL_VERSION = "1.0.0"  # bump on any change to the checks, the scoring or the judge prompt


class EvalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    judge_model: str = "claude-sonnet-5-5"
    # A dimension scoring below this blocks the advice (REGENERATE = not approved; no automatic retry).
    pass_threshold: int = Field(default=7, ge=0, le=10)
    # What a medium finding does: send to a human reviewer, or block outright.
    medium_policy: Literal["HUMAN_REVIEW", "FAIL"] = "HUMAN_REVIEW"
    version: str = EVAL_VERSION


def load_config() -> EvalConfig:
    s = get_settings()
    return EvalConfig(enabled=s.ai_eval_enabled, judge_model=s.ai_judge_model)
