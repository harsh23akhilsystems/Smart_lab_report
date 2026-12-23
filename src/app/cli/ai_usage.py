"""How many tokens the AI key has used.   make ai-usage   (or: uv run python -m app.cli.ai_usage [days])

Reads the ai_usage table (one row per AI request). Prints totals per model and purpose, for all time
and for the last N days (default 7). Counts only: no report contents.
"""

import sys
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.db import collection
from app.models import AIUsage


def _table(title: str, since: datetime | None) -> None:
    match: dict[str, Any] = {"created_at": {"$gte": since}} if since is not None else {}
    rows = collection(AIUsage).aggregate(
        [
            {"$match": match},
            {
                "$group": {
                    "_id": {"model": "$model", "purpose": "$purpose"},
                    "calls": {"$sum": 1},
                    "input": {"$sum": "$input_tokens"},
                    "cached": {"$sum": "$cached_input_tokens"},
                    "output": {"$sum": "$output_tokens"},
                }
            },
            {"$sort": {"_id.model": 1, "_id.purpose": 1}},
        ]
    )
    print(f"\n{title}")
    print(f"{'model':<22} {'purpose':<13} {'calls':>6} {'input':>11} {'(cached)':>10} {'output':>11}")
    totals = [0, 0, 0, 0]
    for r in rows:
        nums = [r["calls"], r["input"], r["cached"], r["output"]]
        model, purpose = r["_id"]["model"], r["_id"]["purpose"]
        print(f"{model[:22]:<22} {purpose:<13} {nums[0]:>6} {nums[1]:>11,} {nums[2]:>10,} {nums[3]:>11,}")
        totals = [a + b for a, b in zip(totals, nums, strict=True)]
    print(f"{'TOTAL':<36} {totals[0]:>6} {totals[1]:>11,} {totals[2]:>10,} {totals[3]:>11,}")


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    _table("All time", None)
    _table(f"Last {days} days", datetime.now(UTC) - timedelta(days=days))


if __name__ == "__main__":
    main()
