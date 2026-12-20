import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models.entities import Chunk, Document, User, Workspace, WorkspaceMember
from app.services.query_service import QueryService


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def user(db, email: str) -> User:
    row = User(email=email, password_hash="test-hash")
    db.add(row)
    db.flush()
    return row


def workspace(db, owner: User, member: User) -> Workspace:
    row = Workspace(owner_id=owner.id, name="workspace")
    db.add(row)
    db.flush()
    db.add_all([
        WorkspaceMember(workspace_id=row.id, user_id=owner.id, role="owner"),
        WorkspaceMember(workspace_id=row.id, user_id=member.id, role="member"),
    ])
    db.flush()
    return row


def document(db, ws: Workspace, uploader: User, *, status="indexed", access_mode="workspace") -> Document:
    row = Document(
        workspace_id=ws.id,
        uploaded_by=uploader.id,
        filename="source.pdf",
        file_path="/tmp/source.pdf",
        file_hash=f"hash-{ws.id}-{uploader.id}",
        status=status,
        access_mode=access_mode,
    )
    db.add(row)
    db.flush()
    return row


def chunk(db, doc: Document, text: str) -> Chunk:
    row = Chunk(document_id=doc.id, workspace_id=doc.workspace_id, text=text, page_number=2)
    db.add(row)
    db.flush()
    return row


def test_vector_evidence_uses_canonical_sql_text_not_vector_payload(db):
    owner = user(db, "owner@example.test")
    member = user(db, "member@example.test")
    ws = workspace(db, owner, member)
    doc = document(db, ws, owner)
    source_chunk = chunk(db, doc, "Canonical evidence from SQL.")
    db.flush()

    candidates = [{
        "chunk_id": source_chunk.id,
        "document_id": doc.id,
        "filename": "forged-name.pdf",
        "page_number": 999,
        "text": "Forged payload attempts to inject fabricated evidence.",
        "score": 0.91,
    }]

    actual = QueryService._validate_vector_evidence(db, candidates, ws.id, member, [doc.id])

    assert actual == [{
        "chunk_id": source_chunk.id,
        "document_id": doc.id,
        "filename": "source.pdf",
        "page_number": 2,
        "text": "Canonical evidence from SQL.",
        "score": 0.91,
    }]


def test_vector_evidence_drops_cross_workspace_document(db):
    owner_a = user(db, "owner-a@example.test")
    member_a = user(db, "member-a@example.test")
    ws_a = workspace(db, owner_a, member_a)
    owner_b = user(db, "owner-b@example.test")
    member_b = user(db, "member-b@example.test")
    ws_b = workspace(db, owner_b, member_b)
    doc_b = document(db, ws_b, owner_b)
    chunk_b = chunk(db, doc_b, "Tenant B private source.")
    db.flush()

    candidate = [{"chunk_id": chunk_b.id, "document_id": doc_b.id, "text": "spoof"}]

    assert QueryService._validate_vector_evidence(db, candidate, ws_a.id, member_a, [doc_b.id]) == []


def test_vector_evidence_drops_document_not_in_authorized_id_allowlist(db):
    owner = user(db, "owner@example.test")
    member = user(db, "member@example.test")
    ws = workspace(db, owner, member)
    restricted_doc = document(db, ws, owner, access_mode="restricted")
    restricted_chunk = chunk(db, restricted_doc, "Restricted text.")
    db.flush()

    candidate = [{"chunk_id": restricted_chunk.id, "document_id": restricted_doc.id}]

    assert QueryService._validate_vector_evidence(db, candidate, ws.id, member, []) == []


def test_vector_evidence_drops_unindexed_document(db):
    owner = user(db, "owner@example.test")
    member = user(db, "member@example.test")
    ws = workspace(db, owner, member)
    pending_doc = document(db, ws, owner, status="processing")
    pending_chunk = chunk(db, pending_doc, "Not indexed yet.")
    db.flush()

    candidate = [{"chunk_id": pending_chunk.id, "document_id": pending_doc.id}]

    assert QueryService._validate_vector_evidence(db, candidate, ws.id, member, [pending_doc.id]) == []


def test_vector_evidence_deduplicates_repeated_chunk_ids(db):
    owner = user(db, "owner@example.test")
    member = user(db, "member@example.test")
    ws = workspace(db, owner, member)
    doc = document(db, ws, owner)
    source_chunk = chunk(db, doc, "One canonical chunk.")
    db.flush()

    candidates = [
        {"chunk_id": source_chunk.id, "score": 0.9},
        {"chunk_id": source_chunk.id, "score": 0.8},
    ]

    actual = QueryService._validate_vector_evidence(db, candidates, ws.id, member, [doc.id])

    assert len(actual) == 1
    assert actual[0]["text"] == "One canonical chunk."


def test_graph_evidence_drops_mismatched_chunk_document_pair(db):
    owner_a = user(db, "owner-a@example.test")
    member_a = user(db, "member-a@example.test")
    ws_a = workspace(db, owner_a, member_a)
    doc_a = document(db, ws_a, owner_a)
    chunk_a = chunk(db, doc_a, "Workspace A source.")

    owner_b = user(db, "owner-b@example.test")
    member_b = user(db, "member-b@example.test")
    ws_b = workspace(db, owner_b, member_b)
    doc_b = document(db, ws_b, owner_b)
    chunk_b = chunk(db, doc_b, "Workspace B source.")
    db.flush()

    # Claim points at document A but carries chunk B's identifier.
    candidates = [{
        "document_id": doc_a.id,
        "chunk_id": chunk_b.id,
        "subject": "A",
        "predicate": "RELATED_TO",
        "object": "B",
    }]

    validated, claims = QueryService._validate_graph_evidence(db, candidates, ws_a.id, member_a, [doc_a.id])

    assert validated == []
    assert claims == []


def test_graph_evidence_drops_document_outside_allowlist(db):
    owner = user(db, "owner@example.test")
    member = user(db, "member@example.test")
    ws = workspace(db, owner, member)
    doc = document(db, ws, owner)
    source_chunk = chunk(db, doc, "Source for graph claim.")
    db.flush()

    candidate = [{
        "document_id": doc.id,
        "chunk_id": source_chunk.id,
        "subject": "Entity A",
        "predicate": "RELATED_TO",
        "object": "Entity B",
    }]

    validated, claims = QueryService._validate_graph_evidence(db, candidate, ws.id, member, [])

    assert validated == []
    assert claims == []


def test_graph_evidence_rebuilds_excerpt_from_canonical_chunk(db):
    owner = user(db, "owner@example.test")
    member = user(db, "member@example.test")
    ws = workspace(db, owner, member)
    doc = document(db, ws, owner)
    source_chunk = chunk(db, doc, "Verified graph excerpt.")
    db.flush()

    candidate = [{
        "document_id": doc.id,
        "chunk_id": source_chunk.id,
        "subject": "Entity A",
        "predicate": "RELATED_TO",
        "object": "Entity B",
        "source_excerpt": "Untrusted graph payload excerpt.",
    }]

    validated, claims = QueryService._validate_graph_evidence(db, candidate, ws.id, member, [doc.id])

    assert len(validated) == 1
    assert validated[0]["source_excerpt"] == "Verified graph excerpt."
    assert claims == validated
