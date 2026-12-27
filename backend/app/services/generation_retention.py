"""Retention-safe garbage collection for retired document index generations.

Collection is deliberately two-phase:
1. Persist missing vector/graph cleanup intent in the SQL outbox.
2. Delete SQL chunk/generation history only after both external stores confirm
   cleanup for every chunk in that generation.

A live document pointer is always authoritative and is never collected.
"""
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, delete, or_

from app.models.entities import Chunk, Document, IndexCleanupTask, IndexGeneration
from app.services.cleanup_outbox import add_cleanup_tasks


DEFAULT_RETENTION_DAYS = 30
MAX_BATCH_SIZE = 200
RESOURCE_TYPES = ("vector", "graph")


def collect_retired_generations(
    db,
    *,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    limit: int = 50,
    workspace_id: str | None = None,
    dry_run: bool = False,
) -> dict:
    """Schedule safe external cleanup, then purge eligible retired SQL history.

    Dead or in-flight cleanup tasks block metadata deletion. Existing tasks are
    considered coverage even when pending, preventing duplicate outbox entries.
    """
    if retention_days < 1:
        raise ValueError("retention_days must be at least 1")
    limit = max(1, min(int(limit), MAX_BATCH_SIZE))
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    query = (
        select(IndexGeneration)
        .join(Document, Document.id == IndexGeneration.document_id)
        .where(
            IndexGeneration.status.in_(("retired", "failed")),
            IndexGeneration.created_at <= cutoff,
            or_(Document.active_generation_id.is_(None), Document.active_generation_id != IndexGeneration.id),
        )
        .order_by(IndexGeneration.created_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    if workspace_id is not None:
        query = query.where(IndexGeneration.workspace_id == workspace_id)
    candidates = db.scalars(query).all()

    result = {
        "examined": len(candidates),
        "cleanup_tasks_created": 0,
        "generations_purged": 0,
        "blocked": 0,
        "dry_run": dry_run,
    }
    if dry_run:
        return result

    for generation in candidates:
        chunk_ids = db.scalars(
            select(Chunk.id).where(
                Chunk.document_id == generation.document_id,
                Chunk.generation_id == generation.id,
            )
        ).all()
        if not chunk_ids:
            # A failed staging generation may already have had its SQL chunks
            # removed; retain its metadata until any corresponding outbox work
            # for this document is fully resolved.
            tasks = db.scalars(
                select(IndexCleanupTask).where(
                    IndexCleanupTask.document_id == generation.document_id,
                    IndexCleanupTask.status.in_(("pending", "processing", "dead")),
                )
            ).all()
            if tasks:
                result["blocked"] += 1
                continue
            db.delete(generation)
            result["generations_purged"] += 1
            continue

        wanted = set(chunk_ids)
        tasks = db.scalars(
            select(IndexCleanupTask).where(
                IndexCleanupTask.document_id == generation.document_id,
            )
        ).all()
        covered = {resource: set() for resource in RESOURCE_TYPES}
        completed = {resource: set() for resource in RESOURCE_TYPES}
        for task in tasks:
            if task.resource_type not in covered:
                continue
            task_ids = set(json.loads(task.chunk_ids_json or "[]"))
            covered[task.resource_type].update(task_ids)
            if task.status == "completed":
                completed[task.resource_type].update(task_ids)

        missing = wanted - covered["vector"] | wanted - covered["graph"]
        if missing:
            if not dry_run:
                result["cleanup_tasks_created"] += add_cleanup_tasks(
                    db, generation.document_id, generation.workspace_id, sorted(missing)
                )
            result["blocked"] += 1
            continue

        if all(wanted.issubset(completed[resource]) for resource in RESOURCE_TYPES):
            db.execute(delete(Chunk).where(
                Chunk.document_id == generation.document_id,
                Chunk.generation_id == generation.id,
            ))
            db.delete(generation)
            result["generations_purged"] += 1
        else:
            result["blocked"] += 1

    db.commit()
    return result
