import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.entities import IndexCleanupTask
from app.services import cleanup_outbox


def _db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, autoflush=False)()


def _task(db, *, resource="vector", attempts=0):
    task = IndexCleanupTask(
        document_id="doc-1",
        workspace_id="ws-1",
        resource_type=resource,
        chunk_ids_json=json.dumps(["chunk-1", "chunk-2"]),
        status="pending",
        attempts=attempts,
        next_attempt_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    db.add(task)
    db.commit()
    return task.id


def test_outbox_completes_vector_and_graph_cleanup_idempotently(monkeypatch):
    engine, db = _db()
    deleted_vectors = []
    deleted_graph = []
    monkeypatch.setattr(cleanup_outbox, "delete_chunks", lambda ids: deleted_vectors.extend(ids))

    def capture_graph_cleanup(workspace_id, document_id, chunk_ids):
        deleted_graph.append((workspace_id, document_id, list(chunk_ids)))

    monkeypatch.setattr(cleanup_outbox, "delete_document_claims", capture_graph_cleanup)
    try:
        cleanup_outbox.add_cleanup_tasks(db, "doc-1", "ws-1", ["chunk-2", "chunk-1", "chunk-1"])
        db.commit()
        result = cleanup_outbox.process_cleanup_outbox(db)
        tasks = db.scalars(select(IndexCleanupTask)).all()
        assert result["completed"] == 2
        assert all(task.status == "completed" for task in tasks)
        assert deleted_vectors == ["chunk-1", "chunk-2"]
        assert deleted_graph == [("ws-1", "doc-1", ["chunk-1", "chunk-2"])]
    finally:
        db.close()
        engine.dispose()


def test_outbox_retries_transient_external_cleanup_failure(monkeypatch):
    engine, db = _db()
    monkeypatch.setattr(
        cleanup_outbox, "delete_chunks",
        lambda ids: (_ for _ in ()).throw(ConnectionError("qdrant unavailable")),
    )
    try:
        task_id = _task(db)
        result = cleanup_outbox.process_cleanup_outbox(db)
        task = db.get(IndexCleanupTask, task_id)
        assert result["retrying"] == 1
        assert result["next_retry_seconds"] == 30
        assert task.status == "pending"
        assert task.attempts == 1
        assert "qdrant unavailable" in task.last_error
        assert task.next_attempt_at > datetime.now(timezone.utc).replace(tzinfo=None)
    finally:
        db.close()
        engine.dispose()


def test_outbox_moves_permanently_failing_task_to_dead_letter(monkeypatch):
    engine, db = _db()
    monkeypatch.setattr(
        cleanup_outbox, "delete_chunks",
        lambda ids: (_ for _ in ()).throw(ConnectionError("persistent failure")),
    )
    try:
        task_id = _task(db, attempts=7)
        result = cleanup_outbox.process_cleanup_outbox(db)
        task = db.get(IndexCleanupTask, task_id)
        assert result["dead"] == 1
        assert task.status == "dead"
        assert task.attempts == 8
        assert "persistent failure" in task.last_error
    finally:
        db.close()
        engine.dispose()


def test_outbox_reclaims_expired_processing_lease(monkeypatch):
    engine, db = _db()
    deleted = []
    monkeypatch.setattr(cleanup_outbox, "delete_chunks", lambda ids: deleted.extend(ids))
    try:
        task_id = _task(db)
        task = db.get(IndexCleanupTask, task_id)
        task.status = "processing"
        task.locked_at = datetime.now(timezone.utc) - timedelta(minutes=11)
        db.commit()

        result = cleanup_outbox.process_cleanup_outbox(db)
        task = db.get(IndexCleanupTask, task_id)
        assert result["completed"] == 1
        assert task.status == "completed"
        assert task.attempts == 1
        assert deleted == ["chunk-1", "chunk-2"]
    finally:
        db.close()
        engine.dispose()
