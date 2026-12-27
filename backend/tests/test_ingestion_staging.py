import json
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.entities import User, Workspace, Document, Chunk, IndexGeneration, IndexCleanupTask
from app.services import ingestion


def _indexed_document():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    user = User(email="reindex@example.com", password_hash="test")
    session.add(user); session.flush()
    workspace = Workspace(owner_id=user.id, name="reindex")
    session.add(workspace); session.flush()
    document = Document(
        workspace_id=workspace.id, uploaded_by=user.id,
        filename="source.pdf", file_path="source.pdf",
        file_hash="a" * 64, status="indexed", stage="indexed", progress=100,
    )
    session.add(document); session.flush()
    old_generation = IndexGeneration(
        document_id=document.id, workspace_id=workspace.id,
        status="active", chunk_count=1,
    )
    session.add(old_generation); session.flush()
    document.active_generation_id = old_generation.id
    old_chunk = Chunk(
        document_id=document.id, workspace_id=workspace.id,
        generation_id=old_generation.id,
        text="previous indexed content", page_number=1,
    )
    session.add(old_chunk); session.commit()
    return engine, session, document.id, old_chunk.id


def _mock_pipeline(monkeypatch):
    monkeypatch.setattr(ingestion, "parse_pdf", lambda _: ["page"])
    monkeypatch.setattr(
        ingestion, "chunk_pages",
        lambda _: [{"text": "replacement content", "page_number": 1}],
    )
    monkeypatch.setattr(ingestion, "extract_claims", lambda _: [])
    monkeypatch.setattr(ingestion, "store_claims", lambda *args: (0, 0))


def test_failed_reindex_preserves_previous_sql_chunks_and_index(monkeypatch):
    engine, db, document_id, old_chunk_id = _indexed_document()
    _mock_pipeline(monkeypatch)
    cleaned = []

    def fail_upsert(*args):
        raise RuntimeError("vector write failed")

    monkeypatch.setattr(ingestion, "upsert_chunks", fail_upsert)
    monkeypatch.setattr(ingestion, "delete_chunks", lambda ids: cleaned.extend(ids))
    monkeypatch.setattr(ingestion, "delete_document_claims", lambda *args: None)
    try:
        try:
            ingestion.process_document(db, document_id)
            assert False, "expected staged vector write to fail"
        except RuntimeError as exc:
            assert "vector write failed" in str(exc)
        document = db.get(Document, document_id)
        chunks = db.scalars(select(Chunk).where(Chunk.document_id == document_id)).all()
        assert document.status == "indexed"
        assert document.stage == "reindex_failed"
        assert document.active_generation_id is not None
        assert db.get(IndexGeneration, document.active_generation_id).status == "active"
        assert [chunk.id for chunk in chunks] == [old_chunk_id]
        failed = db.scalars(select(IndexGeneration).where(IndexGeneration.document_id == document_id)).all()
        assert sorted(item.status for item in failed) == ["active", "failed"]
        cleanup = db.scalars(select(IndexCleanupTask)).all()
        assert len(cleanup) == 2
        assert {task.resource_type for task in cleanup} == {"vector", "graph"}
        assert all(json.loads(task.chunk_ids_json) == [old_chunk_id] for task in cleanup)
    finally:
        db.close(); engine.dispose()


def test_successful_reindex_activates_new_chunks_then_retires_old(monkeypatch):
    engine, db, document_id, old_chunk_id = _indexed_document()
    _mock_pipeline(monkeypatch)
    retired_vectors = []
    retired_graph_chunks = []
    monkeypatch.setattr(ingestion, "upsert_chunks", lambda *args: None)
    monkeypatch.setattr(ingestion, "delete_chunks", lambda ids: retired_vectors.extend(ids))
    monkeypatch.setattr(
        ingestion, "delete_document_claims",
        lambda doc_id, ids=None: retired_graph_chunks.extend(ids or []),
    )
    try:
        ingestion.process_document(db, document_id)
        document = db.get(Document, document_id)
        chunks = db.scalars(select(Chunk).where(Chunk.document_id == document_id)).all()
        assert document.status == "indexed"
        assert document.stage == "indexed"
        assert len(chunks) == 2  # Retired SQL chunks remain available for version history.
        active_chunks = [chunk for chunk in chunks if chunk.generation_id == document.active_generation_id]
        assert len(active_chunks) == 1
        assert active_chunks[0].text == "replacement content"
        assert active_chunks[0].id != old_chunk_id
        assert document.active_generation_id is not None
        generations = db.scalars(select(IndexGeneration).where(IndexGeneration.document_id == document_id)).all()
        assert sorted(g.status for g in generations) == ["active", "retired"]
        cleanup = db.scalars(select(IndexCleanupTask)).all()
        assert len(cleanup) == 2
        assert {task.resource_type for task in cleanup} == {"vector", "graph"}
        assert all(json.loads(task.chunk_ids_json) == [old_chunk_id] for task in cleanup)
    finally:
        db.close(); engine.dispose()
