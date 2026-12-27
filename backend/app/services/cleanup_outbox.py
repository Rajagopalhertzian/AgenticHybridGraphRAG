"""Transactional outbox for retryable Qdrant and Neo4j cleanup."""
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select

from app.models.entities import IndexCleanupTask
from app.services.vector_store import delete_chunks
from app.services.graph_store import delete_document_claims


MAX_ATTEMPTS = 8
LOCK_LEASE = timedelta(minutes=10)


def add_cleanup_tasks(db, document_id: str, workspace_id: str, chunk_ids: list[str]):
    """Persist one idempotent cleanup operation per external store in caller transaction."""
    if not chunk_ids:
        return 0
    for resource_type in ("vector", "graph"):
        db.add(
            IndexCleanupTask(
                document_id=document_id,
                workspace_id=workspace_id,
                resource_type=resource_type,
                chunk_ids_json=json.dumps(sorted(set(chunk_ids))),
                status="pending",
                attempts=0,
                next_attempt_at=datetime.now(timezone.utc),
            )
        )
    return 2


def process_cleanup_outbox(db, *, limit: int = 50) -> dict:
    """Process due cleanup tasks; failed tasks receive bounded exponential backoff."""
    now = datetime.now(timezone.utc)
    stale_before = now - LOCK_LEASE
    tasks = db.scalars(
        select(IndexCleanupTask)
        .where(
            or_(
                (IndexCleanupTask.status == "pending") & (IndexCleanupTask.next_attempt_at <= now),
                (IndexCleanupTask.status == "processing") & (IndexCleanupTask.locked_at <= stale_before),
            )
        )
        .order_by(IndexCleanupTask.created_at)
        .limit(max(1, min(limit, 500)))
        .with_for_update(skip_locked=True)
    ).all()

    task_ids = [task.id for task in tasks]
    for task in tasks:
        task.status = "processing"
        task.locked_at = now
        task.attempts += 1
    if tasks:
        db.commit()

    counts = {"completed": 0, "retrying": 0, "dead": 0, "next_retry_seconds": None}
    for task_id in task_ids:
        task = db.get(IndexCleanupTask, task_id)
        if not task:
            continue
        try:
            chunk_ids = json.loads(task.chunk_ids_json or "[]")
            if task.resource_type == "vector":
                delete_chunks(chunk_ids)
            elif task.resource_type == "graph":
                delete_document_claims(task.workspace_id, task.document_id, chunk_ids)
            else:
                raise ValueError(f"Unsupported cleanup resource type: {task.resource_type}")
            task.status = "completed"
            task.completed_at = datetime.now(timezone.utc)
            task.locked_at = None
            task.last_error = None
            counts["completed"] += 1
        except Exception as exc:
            task.last_error = str(exc)[:2000]
            task.locked_at = None
            if task.attempts >= MAX_ATTEMPTS:
                task.status = "dead"
                counts["dead"] += 1
            else:
                task.status = "pending"
                delay = min(30 * (2 ** (task.attempts - 1)), 3600)
                task.next_attempt_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                current = counts["next_retry_seconds"]
                counts["next_retry_seconds"] = delay if current is None else min(current, delay)
                counts["retrying"] += 1
        db.commit()
    return counts
