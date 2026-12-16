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


def test_document_metadata_requires_read_access_and_returns_allowlisted_fields(query_db):
    from app.services.query_service import QueryService

    db, member, public_doc, restricted_doc, *_ = query_db
    service = QueryService()
    metadata = service.get_document_metadata(db, user=member, workspace_id="ws", document_id=public_doc.id)
    assert metadata["document_id"] == public_doc.id
    assert metadata["filename"] == "public.pdf"
    assert "file_path" not in metadata
    with pytest.raises(HTTPException) as exc:
        service.get_document_metadata(db, user=member, workspace_id="ws", document_id=restricted_doc.id)
    assert exc.value.status_code == 404


def test_document_excerpt_is_acl_checked_and_character_bounded(query_db):
    from app.services.query_service import QueryService

    db, member, public_doc, restricted_doc, public_chunk, _ = query_db
    service = QueryService()
    result = service.get_document_excerpt(
        db, user=member, workspace_id="ws", document_id=public_doc.id, page_number=3, max_chars=12
    )
    assert result["excerpts"][0]["chunk_id"] == public_chunk.id
    assert result["excerpts"][0]["text"] == "Canonical au"
    assert result["truncated"] is True
    with pytest.raises(HTTPException) as exc:
        service.get_document_excerpt(db, user=member, workspace_id="ws", document_id=restricted_doc.id)
    assert exc.value.status_code == 404


def test_retrieve_evidence_returns_canonical_chunks_without_answer_generation(query_db, monkeypatch):
    from app.schemas import ChatRequest
    import app.services.query_service as query_module

    db, member, public_doc, _, public_chunk, _ = query_db
    monkeypatch.setattr(
        query_module,
        "retrieve",
        lambda *args, **kwargs: (
            [{"chunk_id": public_chunk.id, "text": "spoofed vector text"}],
            {"vector_candidates": [], "lexical_candidates": []},
        ),
    )
    result = QueryService().retrieve_evidence(
        db,
        workspace_id="ws",
        user=member,
        request=ChatRequest(question="What does the document say?", retrieval_mode="vector"),
    )
    assert len(result["evidence"]) == 1
    assert result["evidence"][0]["document_id"] == public_doc.id
    assert result["evidence"][0]["text"] == "Canonical authorized source text."
    assert result["trace"]["execution_events"][0]["node"] == "vector_retrieval"
    assert result["trace"]["execution_events"][-1]["node"] == "evidence_evaluator"
    assert result["trace"]["retry_count"] == 0
    assert "answer" not in result


def test_query_service_skips_generation_when_authorized_retrieval_is_empty(query_db, monkeypatch):
    from app.schemas import ChatRequest
    import app.services.query_service as query_module

    db, member, *_ = query_db
    monkeypatch.setattr(query_module, "retrieve", lambda *args, **kwargs: ([], {}))
    monkeypatch.setattr(
        query_module,
        "generate_answer",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("generation must be skipped")),
    )
    response = QueryService().execute(
        db,
        workspace_id="ws",
        user=member,
        request=ChatRequest(question="What does the source say?", retrieval_mode="vector"),
        persist_conversation=False,
    )
    assert response.evidence_quality == "insufficient_evidence"
    assert "could not find sufficient authorized evidence" in response.answer
    assert response.retrieval_trace["evidence_assessment"]["sufficient"] is False
    assert response.retrieval_trace["execution_steps"][-1] == "verify_output"


def test_query_service_marks_uncited_generation_as_partially_supported(query_db, monkeypatch):
    from app.schemas import ChatRequest
    import app.services.query_service as query_module

    db, member, public_doc, _, public_chunk, _ = query_db
    monkeypatch.setattr(
        query_module,
        "retrieve",
        lambda *args, **kwargs: ([{"chunk_id": public_chunk.id}], {}),
    )
    monkeypatch.setattr(query_module, "generate_answer", lambda *args, **kwargs: "The answer is in the source.")
    response = QueryService().execute(
        db,
        workspace_id="ws",
        user=member,
        request=ChatRequest(question="What does the source say?", retrieval_mode="vector"),
        persist_conversation=False,
    )
    assert response.evidence_quality == "partially_supported"
    assert response.citations[0].document_id == public_doc.id
    assert response.retrieval_trace["answer_verification"]["reason_code"] == "citation_coverage_incomplete"
    serialized_trace = str(response.retrieval_trace)
    assert "What does the source say?" not in serialized_trace
    assert "Canonical authorized source text." not in serialized_trace
    assert "vector_candidate_count" in response.retrieval_trace
    assert "vector_candidates" not in response.retrieval_trace


def test_provider_failure_returns_safe_503_without_persisting_conversation(query_db, monkeypatch):
    from sqlalchemy import func, select
    from app.models.entities import AuditEvent, Conversation, Message
    from app.schemas import ChatRequest
    import app.services.query_service as query_module

    db, member, _, _, public_chunk, _ = query_db
    monkeypatch.setattr(
        query_module,
        "retrieve",
        lambda *args, **kwargs: ([{"chunk_id": public_chunk.id}], {}),
    )

    def fail_generation(*args, **kwargs):
        raise RuntimeError("provider response contained secret-token-value")

    monkeypatch.setattr(query_module, "generate_answer", fail_generation)
    with pytest.raises(HTTPException) as exc:
        QueryService().execute(
            db,
            workspace_id="ws",
            user=member,
            request=ChatRequest(question="What does the source say?", retrieval_mode="vector"),
            persist_conversation=True,
        )

    assert exc.value.status_code == 503
    assert exc.value.detail == {
        "code": "model_provider_unavailable",
        "message": "Answer generation is temporarily unavailable. Please retry later.",
    }
    assert "secret-token-value" not in str(exc.value.detail)
    assert db.scalar(select(func.count()).select_from(Conversation)) == 0
    assert db.scalar(select(func.count()).select_from(Message)) == 0
    assert db.scalar(select(func.count()).select_from(AuditEvent)) == 0


def test_query_service_rejects_document_filter_from_another_workspace(query_db):
    from app.models.entities import Document, Workspace
    from app.schemas import ChatRequest

    db, member, *_ = query_db
    foreign_owner = User(id="foreign-owner", email="foreign@example.com", password_hash="x")
    foreign_workspace = Workspace(id="foreign-ws", owner_id=foreign_owner.id, name="foreign")
    db.add_all([foreign_owner, foreign_workspace])
    db.flush()
    foreign_document = Document(
        id="foreign-doc", workspace_id=foreign_workspace.id, uploaded_by=foreign_owner.id,
        filename="foreign.pdf", file_path="/tmp/foreign.pdf", file_hash="f" * 64,
        status="indexed", access_mode="workspace",
    )
    db.add(foreign_document)
    db.commit()

    with pytest.raises(HTTPException) as exc:
        QueryService().retrieve_evidence(
            db,
            workspace_id="ws",
            user=member,
            request=ChatRequest(
                question="What does this document say?",
                retrieval_mode="vector",
                document_ids=[foreign_document.id],
            ),
        )
    assert exc.value.status_code == 400
    assert "not indexed or permitted" in str(exc.value.detail)



def test_restricted_document_is_excluded_from_retrieval_and_chat_evidence(query_db, monkeypatch):
    from app.schemas import ChatRequest
    import app.services.query_service as query_module

    db, member, public_doc, restricted_doc, public_chunk, restricted_chunk = query_db
    raw = [
        {"chunk_id": public_chunk.id, "document_id": public_doc.id},
        {"chunk_id": restricted_chunk.id, "document_id": restricted_doc.id},
    ]
    monkeypatch.setattr(query_module, "retrieve", lambda *args, **kwargs: (raw, {}))
    monkeypatch.setattr(query_module, "generate_answer", lambda question, evidence, claims: (
        "Public source answer [S1]" if all(item["document_id"] == public_doc.id for item in evidence)
        else (_ for _ in ()).throw(AssertionError("restricted evidence reached generation"))
    ))
    request = ChatRequest(question="Summarize the authorized material", retrieval_mode="vector")

    evidence_result = QueryService().retrieve_evidence(
        db, workspace_id="ws", user=member, request=request
    )
    assert [item["document_id"] for item in evidence_result["evidence"]] == [public_doc.id]
    assert restricted_doc.id not in str(evidence_result)

    response = QueryService().execute(
        db, workspace_id="ws", user=member, request=request, persist_conversation=False
    )
    assert response.answer == "Public source answer [S1]"
    assert all(item.document_id != restricted_doc.id for item in response.citations)
    assert restricted_doc.filename not in str(response.model_dump(mode="json"))



@pytest.mark.parametrize(
    "provider_error",
    [
        TimeoutError("provider timeout: secret-timeout-value"),
        RuntimeError("429 rate limit: secret-rate-limit-value"),
    ],
)
def test_provider_timeout_and_rate_limit_are_normalized(query_db, monkeypatch, provider_error):
    from app.schemas import ChatRequest
    import app.services.query_service as query_module

    db, member, _, _, public_chunk, _ = query_db
    monkeypatch.setattr(
        query_module, "retrieve",
        lambda *args, **kwargs: ([{"chunk_id": public_chunk.id}], {}),
    )
    monkeypatch.setattr(
        query_module, "generate_answer",
        lambda *args, **kwargs: (_ for _ in ()).throw(provider_error),
    )
    with pytest.raises(HTTPException) as exc:
        QueryService().execute(
            db, workspace_id="ws", user=member,
            request=ChatRequest(question="Answer from the source", retrieval_mode="vector"),
            persist_conversation=False,
        )
    assert exc.value.status_code == 503
    assert exc.value.detail["code"] == "model_provider_unavailable"
    assert "secret-timeout-value" not in str(exc.value.detail)
    assert "secret-rate-limit-value" not in str(exc.value.detail)
