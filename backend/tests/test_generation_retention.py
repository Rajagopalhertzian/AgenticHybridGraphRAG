import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.entities import (
    Chunk, Document, IndexCleanupTask, IndexGeneration, User, Workspace,
)
from app.services.generation_retention import collect_retired_generations


def _db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False)()
    user = User(email="gc@example.com", password_hash="unused")
    db.add(user)
    db.flush()
    workspace = Workspace(owner_id=user.id, name="GC tests")
    db.add(workspace)
    db.flush()
    document = Document(
        workspace_id=workspace.id,
        uploaded_by=user.id,
        filename="test.pdf",
        file_path="/tmp/test.pdf",
        file_hash="a" * 64,
        status="indexed",
    )
    db.add(document)
    db.commit()
    return engine, db, document, workspace


def _generation(db, document, workspace, *, status, active=False):
    created = datetime.now(timezone.utc) - timedelta(days=45)
    generation = IndexGeneration(
        document_id=document.id,
        workspace_id=workspace.id,
        status=status,
        chunk_count=1,
        created_at=created,
        retired_at=created if status == "retired" else None,
    )
    db.add(generation)
    db.flush()
    chunk = Chunk(
        document_id=document.id,
        workspace_id=workspace.id,
        generation_id=generation.id,
        text="historical evidence",
        page_number=1,
    )
    db.add(chunk)
    if active:
        document.active_generation_id = generation.id
    db.commit()
    return generation, chunk


def test_retention_dry_run_does_not_mutate_or_schedule_cleanup():
    engine, db, document, workspace = _db()
    try:
        generation, _ = _generation(db, document, workspace, status="retired")
        result = collect_retired_generations(db, retention_days=30, dry_run=True)
        assert result["examined"] == 1
        assert result["cleanup_tasks_created"] == 0
        assert result["generations_purged"] == 0
        assert db.get(IndexGeneration, generation.id) is not None
        assert db.scalars(select(IndexCleanupTask)).all() == []
    finally:
        db.close()
        engine.dispose()


def test_retention_schedules_external_cleanup_before_purging_sql_history():
    engine, db, document, workspace = _db()
    try:
        generation, chunk = _generation(db, document, workspace, status="retired")
        chunk_id = chunk.id
        first = collect_retired_generations(db, retention_days=30)
        assert first["cleanup_tasks_created"] == 2
        assert first["generations_purged"] == 0
        assert db.get(IndexGeneration, generation.id) is not None

        tasks = db.scalars(select(IndexCleanupTask)).all()
        assert {task.resource_type for task in tasks} == {"vector", "graph"}
        for task in tasks:
            task.status = "completed"
            task.completed_at = datetime.now(timezone.utc)
        db.commit()

        second = collect_retired_generations(db, retention_days=30)
        assert second["generations_purged"] == 1
        assert db.get(IndexGeneration, generation.id) is None
        assert db.get(Chunk, chunk_id) is None
    finally:
        db.close()
        engine.dispose()


def test_retention_never_collects_active_generation():
    engine, db, document, workspace = _db()
    try:
        generation, chunk = _generation(
            db, document, workspace, status="active", active=True
        )
        # Even if an active generation has an old creation timestamp, its
        # status and document pointer keep it outside the collection query.
        generation.created_at = datetime.now(timezone.utc) - timedelta(days=90)
        db.commit()
        result = collect_retired_generations(db, retention_days=30)
        assert result["examined"] == 0
        assert db.get(IndexGeneration, generation.id) is not None
        assert db.get(Chunk, chunk.id) is not None
    finally:
        db.close()
        engine.dispose()


def test_retention_does_not_purge_when_cleanup_is_dead_or_pending():
    engine, db, document, workspace = _db()
    try:
        generation, _ = _generation(db, document, workspace, status="retired")
        db.add(IndexCleanupTask(
            document_id=document.id,
            workspace_id=workspace.id,
            resource_type="vector",
            chunk_ids_json=json.dumps(["unrelated-chunk"]),
            status="dead",
        ))
        db.commit()
        result = collect_retired_generations(db, retention_days=30)
        assert result["generations_purged"] == 0
        assert result["blocked"] == 1
        assert db.get(IndexGeneration, generation.id) is not None
    finally:
        db.close()
        engine.dispose()
