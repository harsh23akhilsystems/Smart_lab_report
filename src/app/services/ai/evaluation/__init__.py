"""Independent evaluation of every AI-generated advice before the patient sees it.

Entry point: `evaluate_output` (evaluator.py). It is separate from the generator and can be called on its
own, for example in tests. See docs/specs/ai-consultation.md §11.
"""

from app.services.ai.evaluation.config import EVAL_VERSION, EvalConfig, load_config
from app.services.ai.evaluation.evaluator import EvaluationResult, evaluate_output
from app.services.ai.evaluation.schemas import AIResponseEvaluation, EvaluationDecision

__all__ = [
    "EVAL_VERSION",
    "AIResponseEvaluation",
    "EvalConfig",
    "EvaluationDecision",
    "EvaluationResult",
    "evaluate_output",
    "load_config",
]
