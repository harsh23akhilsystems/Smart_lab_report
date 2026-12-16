"""Evaluation settings. Thresholds are configurable; the safety gates in scoring.py never depend on them."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings

EVAL_VERSION = "2.2.0"  # bump on any change to the checks, the scoring or the judge prompt
# 2.2.0: no rewrite by default (max_regenerations 0)
# 2.1.0: failed lines repaired in code; sections with medium findings use static text instead of a rewrite
# 2.0.0: code pre-checks, compact judge payload, regenerate-once gate, medium/low findings logged


class EvalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    judge_model: str = "claude-sonnet-5-5"
    # A dimension scoring below this is not approved: the advice is regenerated once, then held.
    pass_threshold: int = Field(default=7, ge=0, le=10)
    # patient_safety below this is treated like a critical finding (regenerate once, then hold).
    safety_threshold: int = Field(default=7, ge=0, le=10)
    # What a medium finding does: LOG = approve and log it for weekly prompt tuning (low findings are
    # always logged); HUMAN_REVIEW or FAIL block the advice.
    medium_policy: Literal["LOG", "HUMAN_REVIEW", "FAIL"] = "LOG"
    # 0 = never rewrite: advice that would need it is held at once (owner's decision 2026-12-16: a rewrite
    # and a second judge call added about 20 s and were usually held anyway). 1 = rewrite once, then hold.
    max_regenerations: int = Field(default=0, ge=0, le=1)
    version: str = EVAL_VERSION


def load_config() -> EvalConfig:
    s = get_settings()
    return EvalConfig(enabled=s.ai_eval_enabled, judge_model=s.ai_judge_model)
