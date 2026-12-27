from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.entities import (
    User, Workspace, WorkspaceMember, Document, Chunk, IndexGeneration,
)
from app.services import retrieval
from app.services.query_service import QueryService


def test_only_active_generation_can_supply_vector_and_graph_evidence(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False)()

    try:
        user = User(email="generation-filter@example.com", password_hash="test")
        db.add(user)
        db.flush()
        workspace = Workspace(owner_id=user.id, name="generation-filter")
        db.add(workspace)
        db.flush()
        db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))
        document = Document(
            workspace_id=workspace.id,
            uploaded_by=user.id,
            filename="versioned.pdf",
            file_path="versioned.pdf",
            file_hash="b" * 64,
            status="indexed",
            access_mode="workspace",
        )
        db.add(document)
        db.flush()

        active_generation = IndexGeneration(
            document_id=document.id,
            workspace_id=workspace.id,
            status="active",
            chunk_count=1,
        )
        retired_generation = IndexGeneration(
            document_id=document.id,
            workspace_id=workspace.id,
            status="retired",
            chunk_count=1,
        )
        db.add_all([active_generation, retired_generation])
        db.flush()
        document.active_generation_id = active_generation.id
        active_chunk = Chunk(
            document_id=document.id,
            workspace_id=workspace.id,
            generation_id=active_generation.id,
            text="current source of truth",
            page_number=1,
        )
        retired_chunk = Chunk(
            document_id=document.id,
            workspace_id=workspace.id,
            generation_id=retired_generation.id,
            text="obsolete source must not be cited",
            page_number=1,
        )
        db.add_all([active_chunk, retired_chunk])
        db.commit()

        def fake_search(*args, **kwargs):
            return [
                SimpleNamespace(
                    id=retired_chunk.id,
                    payload={
                        "chunk_id": retired_chunk.id,
                        "document_id": document.id,
                        "text": retired_chunk.text,
                        "page_number": 1,
                    },
                ),
                SimpleNamespace(
                    id=active_chunk.id,
                    payload={
                        "chunk_id": active_chunk.id,
                        "document_id": document.id,
                        "text": active_chunk.text,
                        "page_number": 1,
                    },
                ),
            ]

        monkeypatch.setattr(retrieval.vector_store, "search", fake_search)
        vector_items = retrieval.retrieve(
            db, workspace.id, "current source", top_k=5, mode="vector"
        )
        assert [item["chunk_id"] for item in vector_items] == [active_chunk.id]

        vector_validated = QueryService._validate_vector_evidence(
            db,
            [
                {"chunk_id": retired_chunk.id},
                {"chunk_id": active_chunk.id},
            ],
            workspace.id,
            user,
            [document.id],
        )
        assert [item["chunk_id"] for item in vector_validated] == [active_chunk.id]

        graph_validated, _ = QueryService._validate_graph_evidence(
            db,
            [
                {
                    "document_id": document.id,
                    "chunk_id": retired_chunk.id,
                    "subject": "Old",
                    "predicate": "RELATED_TO",
                    "object": "Evidence",
                },
                {
                    "document_id": document.id,
                    "chunk_id": active_chunk.id,
                    "subject": "Current",
                    "predicate": "RELATED_TO",
                    "object": "Evidence",
                },
            ],
            workspace.id,
            user,
            [document.id],
        )
        assert [item["chunk_id"] for item in graph_validated] == [active_chunk.id]
    finally:
        db.close()
        engine.dispose()
