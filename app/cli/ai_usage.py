"""How many tokens the AI key has used.   make ai-usage   (or: uv run python -m app.cli.ai_usage [days])

Reads the ai_usage table (one row per AI request). Prints totals per model and purpose, for all time
and for the last N days (default 7). Counts only: no report contents.
"""

import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import AIUsage

COLUMNS = (
    func.count(AIUsage.id),
    func.coalesce(func.sum(AIUsage.input_tokens), 0),
    func.coalesce(func.sum(AIUsage.cached_input_tokens), 0),
    func.coalesce(func.sum(AIUsage.output_tokens), 0),
)


def _table(title: str, since: datetime | None) -> None:
    query = select(AIUsage.model, AIUsage.purpose, *COLUMNS).group_by(AIUsage.model, AIUsage.purpose)
    if since is not None:
        query = query.where(AIUsage.created_at >= since)
    with SessionLocal() as db:
        rows = db.execute(query.order_by(AIUsage.model, AIUsage.purpose)).all()
    print(f"\n{title}")
    print(f"{'model':<22} {'purpose':<13} {'calls':>6} {'input':>11} {'(cached)':>10} {'output':>11}")
    totals = [0, 0, 0, 0]
    for model, purpose, *nums in rows:
        print(f"{model[:22]:<22} {purpose:<13} {nums[0]:>6} {nums[1]:>11,} {nums[2]:>10,} {nums[3]:>11,}")
        totals = [a + b for a, b in zip(totals, nums, strict=True)]
    print(f"{'TOTAL':<36} {totals[0]:>6} {totals[1]:>11,} {totals[2]:>10,} {totals[3]:>11,}")


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    _table("All time", None)
    _table(f"Last {days} days", datetime.now(UTC) - timedelta(days=days))


if __name__ == "__main__":
    main()
