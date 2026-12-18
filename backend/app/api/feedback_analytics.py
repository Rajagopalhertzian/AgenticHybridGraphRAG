from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.entities import AnswerFeedback, User, WorkspaceMember

router = APIRouter()


def summarize_feedback_counts(counts: dict[str, int]) -> dict[str, int | float]:
    helpful = int(counts.get("helpful", 0))
    not_helpful = int(counts.get("not_helpful", 0))
    total = helpful + not_helpful
    return {
        "total": total,
        "helpful": helpful,
        "not_helpful": not_helpful,
        "helpful_rate": round(helpful / total, 4) if total else 0.0,
    }


@router.get("/workspaces/{workspace_id}/feedback/summary")
def feedback_summary(
    workspace_id: str,
    days: int = Query(default=30, ge=1, le=90),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    member = db.scalar(
        select(WorkspaceMember.id).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user.id,
        )
    )
    if not member:
        raise HTTPException(404, "Workspace not found")

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    rating_rows = db.execute(
        select(AnswerFeedback.rating, func.count(AnswerFeedback.id))
        .where(
            AnswerFeedback.workspace_id == workspace_id,
            AnswerFeedback.created_at >= cutoff,
        )
        .group_by(AnswerFeedback.rating)
    ).all()
    counts = {str(rating): int(count) for rating, count in rating_rows}
    daily_rows = db.execute(
        select(func.date(AnswerFeedback.created_at), AnswerFeedback.rating, func.count(AnswerFeedback.id))
        .where(
            AnswerFeedback.workspace_id == workspace_id,
            AnswerFeedback.created_at >= cutoff,
        )
        .group_by(func.date(AnswerFeedback.created_at), AnswerFeedback.rating)
        .order_by(func.date(AnswerFeedback.created_at))
    ).all()

    daily: dict[str, dict[str, int]] = {}
    for day, rating, count in daily_rows:
        key = str(day)
        daily.setdefault(key, {"helpful": 0, "not_helpful": 0})
        if rating in {"helpful", "not_helpful"}:
            daily[key][rating] = int(count)

    return {
        "workspace_id": workspace_id,
        "window_days": days,
        "summary": summarize_feedback_counts(counts),
        "daily": [
            {"date": day, **summarize_feedback_counts(ratings)}
            for day, ratings in daily.items()
        ],
        "note": "Aggregated ratings only; individual users and free-text reasons are not exposed.",
    }
