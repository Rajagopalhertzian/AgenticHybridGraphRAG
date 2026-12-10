import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models.entities import Chunk, Document, User, Workspace, WorkspaceMember
from app.services.query_service import QueryService


@pytest.fixture
def query_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User(id="owner", email="owner@example.com", password_hash="x")
        member = User(id="member", email="member@example.com", password_hash="x")
        workspace = Workspace(id="ws", owner_id=owner.id, name="test")
        db.add_all([owner, member, workspace])
        db.flush()
        db.add_all([
            WorkspaceMember(workspace_id="ws", user_id="owner", role="owner"),
            WorkspaceMember(workspace_id="ws", user_id="member", role="member"),
        ])
        public_doc = Document(
            id="public-doc", workspace_id="ws", uploaded_by="owner",
            filename="public.pdf", file_path="/tmp/public.pdf",
            file_hash="1" * 64, status="indexed", access_mode="workspace",
        )
        restricted_doc = Document(
            id="restricted-doc", workspace_id="ws", uploaded_by="owner",
            filename="restricted.pdf", file_path="/tmp/restricted.pdf",
            file_hash="2" * 64, status="indexed", access_mode="restricted",
        )
        db.add_all([public_doc, restricted_doc])
        db.flush()
        public_chunk = Chunk(
            id="public-chunk", document_id=public_doc.id, workspace_id="ws",
            text="Canonical authorized source text.", page_number=3,
        )
        restricted_chunk = Chunk(
            id="restricted-chunk", document_id=restricted_doc.id, workspace_id="ws",
            text="Restricted source text.", page_number=7,
        )
        db.add_all([public_chunk, restricted_chunk])
        db.commit()
        yield db, member, public_doc, restricted_doc, public_chunk, restricted_chunk
    engine.dispose()


def test_vector_evidence_uses_canonical_chunk_text_and_rejects_restricted_doc(query_db):
    db, member, public_doc, restricted_doc, public_chunk, restricted_chunk = query_db
    result = QueryService._validate_vector_evidence(
        db,
        [
            {
                "chunk_id": public_chunk.id,
                "document_id": public_doc.id,
                "filename": "forged-name.pdf",
                "page_number": 999,
                "text": "Untrusted vector payload text.",
            },
            {
                "chunk_id": restricted_chunk.id,
                "document_id": restricted_doc.id,
                "text": "Restricted payload.",
            },
            {"chunk_id": "deleted-chunk", "document_id": public_doc.id, "text": "Stale payload."},
        ],
        "ws",
        member,
        [public_doc.id, restricted_doc.id],
    )

    assert len(result) == 1
    assert result[0]["filename"] == "public.pdf"
    assert result[0]["page_number"] == 3
    assert result[0]["text"] == "Canonical authorized source text."


def test_graph_evidence_rejects_restricted_document_and_stale_chunk(query_db):
    db, member, public_doc, restricted_doc, public_chunk, restricted_chunk = query_db
    result, claims = QueryService._validate_graph_evidence(
        db,
        [
            {
                "document_id": public_doc.id,
                "chunk_id": public_chunk.id,
                "subject": "A",
                "predicate": "RELATES_TO",
                "object": "B",
            },
            {
                "document_id": restricted_doc.id,
                "chunk_id": restricted_chunk.id,
                "subject": "Secret",
                "predicate": "RELATES_TO",
                "object": "Data",
            },
            {
                "document_id": public_doc.id,
                "chunk_id": "missing-chunk",
                "subject": "Stale",
                "predicate": "RELATES_TO",
                "object": "Claim",
            },
        ],
        "ws",
        member,
        [public_doc.id, restricted_doc.id],
    )

    assert len(result) == 1
    assert result[0]["document_id"] == public_doc.id
    assert len(claims) == 1



def test_workspace_membership_is_required(query_db):
    db, member, *_ = query_db
    with pytest.raises(HTTPException) as exc:
        QueryService._require_workspace(db, "another-workspace", member)
    assert getattr(exc.value, "status_code", None) == 404
