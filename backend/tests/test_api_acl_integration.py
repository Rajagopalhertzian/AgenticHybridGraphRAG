"""HTTP-level regression tests for document/workspace authorization boundaries.

These tests exercise FastAPI routes with a disposable SQLite database. External
retrieval backends are stubbed only where a route delegates to graph retrieval.
"""
from pathlib import Path

import pytest
import json
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import oauth2_scheme
from app.models.entities import (Chunk, Document, User, Workspace, WorkspaceMember, IndexCleanupTask,
    GoldenDataset, EvaluationRun, EvaluationResult, DocumentPermission, AuditEvent, Conversation, Message)
from app.main import app
import app.api.advanced_routes as advanced_routes
import app.api.routes as api_routes


@pytest.fixture
def api_context(tmp_path, monkeypatch):
    # SQLite's in-memory database is connection-scoped. StaticPool keeps one
    # connection shared by the fixture setup and request-scoped DB sessions.
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    owner = User(id="http-owner", email="owner-http@example.com", password_hash="x")
    member = User(id="http-member", email="member-http@example.com", password_hash="x")
    outsider = User(id="http-outsider", email="outsider-http@example.com", password_hash="x")
    workspace = Workspace(id="http-workspace", owner_id=owner.id, name="HTTP ACL workspace")
    pdf_path = tmp_path / "shared.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 test fixture")
    shared = Document(
        id="http-shared-doc", workspace_id=workspace.id, uploaded_by=owner.id,
        filename="shared.pdf", file_path=str(pdf_path), file_hash="1" * 64,
        status="indexed", access_mode="workspace",
    )
    restricted = Document(
        id="http-restricted-doc", workspace_id=workspace.id, uploaded_by=owner.id,
        filename="restricted.pdf", file_path=str(pdf_path), file_hash="2" * 64,
        status="indexed", access_mode="restricted",
    )
    with Session(engine) as db:
        db.add_all([owner, member, outsider, workspace])
        db.flush()
        db.add_all([
            WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role="owner"),
            WorkspaceMember(workspace_id=workspace.id, user_id=member.id, role="member"),
        ])
        db.add_all([shared, restricted])
        db.flush()
        db.add_all([
            Chunk(id="http-shared-chunk", document_id=shared.id, workspace_id=workspace.id,
                  text="Shared canonical content", page_number=1),
            Chunk(id="http-restricted-chunk", document_id=restricted.id, workspace_id=workspace.id,
                  text="Restricted canonical content", page_number=2),
        ])
        db.commit()

    def override_db():
        with Session(engine) as db:
            yield db

    def override_user(token=__import__("fastapi").Depends(oauth2_scheme)):
        with Session(engine) as db:
            user = db.get(User, token)
            if user is None:
                from fastapi import HTTPException
                raise HTTPException(401, "Invalid authentication credentials")
            return user

    # Keep HTTP middleware active but isolate its Redis rate-limit dependency.
    class _RateLimitPipeline:
        def incr(self, key):
            return self

        def expire(self, key, seconds):
            return self

        def execute(self):
            # Commands are INCR/EXPIRE pairs; all counters remain below limits.
            return [1, True, 1, True]

    class _RateLimitRedis:
        def pipeline(self):
            return _RateLimitPipeline()

    monkeypatch.setattr("app.core.observability.redis_connection", lambda: _RateLimitRedis())
    app.dependency_overrides[get_db] = override_db
    from app.core.security import get_current_user
    app.dependency_overrides[get_current_user] = override_user
    client = TestClient(app)
    try:
        yield {"client": client, "engine": engine, "owner": "http-owner",
               "member": "http-member", "outsider": "http-outsider", "workspace": "http-workspace"}
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _headers(user_id):
    return {"Authorization": f"Bearer {user_id}"}


def test_http_document_metadata_and_chunks_hide_restricted_document_from_member(api_context):
    client = api_context["client"]
    headers = _headers(api_context["member"])

    assert client.get("/api/v1/documents/http-shared-doc", headers=headers).status_code == 200
    assert client.get("/api/v1/documents/http-restricted-doc", headers=headers).status_code == 404
    shared_chunks = client.get("/api/v1/documents/http-shared-doc/chunks", headers=headers)
    assert shared_chunks.status_code == 200
    assert [chunk["text"] for chunk in shared_chunks.json()] == ["Shared canonical content"]
    restricted_chunks = client.get("/api/v1/documents/http-restricted-doc/chunks", headers=headers)
    assert restricted_chunks.status_code == 404


def test_http_preview_enforces_document_acl_and_workspace_membership(api_context):
    client = api_context["client"]
    member_headers = _headers(api_context["member"])
    outsider_headers = _headers(api_context["outsider"])

    shared_preview = client.get("/api/v1/documents/http-shared-doc/preview", headers=member_headers)
    assert shared_preview.status_code == 200
    assert shared_preview.headers["content-type"].startswith("application/pdf")
    assert client.get("/api/v1/documents/http-restricted-doc/preview", headers=member_headers).status_code == 404
    assert client.get("/api/v1/documents/http-shared-doc/preview", headers=outsider_headers).status_code == 404


def test_http_graph_route_scopes_graph_query_to_acl_visible_indexed_documents(api_context, monkeypatch):
    captured = {}

    def fake_graph_search(workspace_id, names, limit, document_ids, depth):
        captured["workspace_id"] = workspace_id
        captured["document_ids"] = document_ids
        return []

    monkeypatch.setattr(advanced_routes, "graph_search", fake_graph_search)
    response = api_context["client"].get(
        f"/api/v1/workspaces/{api_context['workspace']}/graph",
        headers=_headers(api_context["member"]),
    )

    assert response.status_code == 200
    assert captured["workspace_id"] == api_context["workspace"]
    assert captured["document_ids"] == ["http-shared-doc"]


def test_http_graph_route_rejects_non_member_workspace(api_context):
    response = api_context["client"].get(
        f"/api/v1/workspaces/{api_context['workspace']}/graph",
        headers=_headers(api_context["outsider"]),
    )
    assert response.status_code == 404



def test_http_document_delete_persists_workspace_scoped_external_cleanup(api_context):
    client = api_context["client"]
    headers = _headers(api_context["owner"])
    response = client.delete("/api/v1/documents/http-shared-doc", headers=headers)

    assert response.status_code == 200
    assert response.json() == {"deleted": True}

    with Session(api_context["engine"]) as db:
        assert db.get(Document, "http-shared-doc") is None
        tasks = db.query(IndexCleanupTask).filter_by(
            document_id="http-shared-doc"
        ).all()
        assert {task.resource_type for task in tasks} == {"vector", "graph"}
        assert all(task.workspace_id == "http-workspace" for task in tasks)
        assert all(json.loads(task.chunk_ids_json) == ["http-shared-chunk"] for task in tasks)

    # The route no longer performs best-effort direct calls that can be
    # swallowed while leaving orphaned external index artifacts behind.


def test_upload_does_not_disclose_inaccessible_restricted_duplicate(api_context, tmp_path, monkeypatch):
    import hashlib
    from types import SimpleNamespace

    content = b"%PDF-1.4 duplicate restricted content"
    digest = hashlib.sha256(content).hexdigest()
    with Session(api_context["engine"]) as db:
        restricted = db.get(Document, "http-restricted-doc")
        restricted.file_hash = digest
        db.commit()

    monkeypatch.setattr(api_routes.settings, "upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(api_routes, "enqueue_ingestion", lambda document_id: SimpleNamespace(id="upload-job"))
    response = api_context["client"].post(
        f"/api/v1/workspaces/{api_context['workspace']}/documents",
        headers=_headers(api_context["member"]),
        files={"file": ("replacement.pdf", content, "application/pdf")},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["duplicate"] is False
    assert payload["document_id"] != "http-restricted-doc"
    assert api_context["client"].get(
        "/api/v1/documents/http-restricted-doc",
        headers=_headers(api_context["member"]),
    ).status_code == 404

    with Session(api_context["engine"]) as db:
        created = db.get(Document, payload["document_id"])
        assert created is not None
        assert created.uploaded_by == api_context["member"]
        assert created.file_hash == digest


def test_upload_returns_visible_duplicate_for_authorized_workspace_document(api_context):
    import hashlib

    content = b"%PDF-1.4 duplicate shared content"
    digest = hashlib.sha256(content).hexdigest()
    with Session(api_context["engine"]) as db:
        shared = db.get(Document, "http-shared-doc")
        shared.file_hash = digest
        db.commit()

    response = api_context["client"].post(
        f"/api/v1/workspaces/{api_context['workspace']}/documents",
        headers=_headers(api_context["member"]),
        files={"file": ("copy.pdf", content, "application/pdf")},
    )

    assert response.status_code == 200
    assert response.json() == {
        "document_id": "http-shared-doc",
        "status": "indexed",
        "duplicate": True,
    }


def test_evaluation_runs_are_private_to_creator_and_require_current_source_access(api_context):
    with Session(api_context["engine"]) as db:
        dataset = GoldenDataset(
            id="http-eval-dataset",
            workspace_id=api_context["workspace"],
            created_by=api_context["owner"],
            name="Restricted source evaluation",
        )
        db.add(dataset)
        db.flush()
        run = EvaluationRun(
            id="http-owner-eval",
            workspace_id=api_context["workspace"],
            dataset_id=dataset.id,
            created_by=api_context["owner"],
            status="completed",
            document_ids_json=json.dumps(["http-restricted-doc"]),
            summary_json=json.dumps({"hybrid": {"answer_correctness": 0.9}}),
        )
        db.add(run)
        db.flush()
        db.add(EvaluationResult(
            run_id=run.id,
            case_id="private-case",
            question="What is the restricted project detail?",
            answer="PRIVATE EVALUATION ANSWER",
            reference_answer="PRIVATE REFERENCE ANSWER",
            retrieval_mode="hybrid",
            retrieved_chunk_ids_json=json.dumps(["http-restricted-chunk"]),
            evidence_json=json.dumps([{
                "document_id": "http-restricted-doc",
                "text": "PRIVATE RESTRICTED EVIDENCE",
            }]),
            metrics_json=json.dumps({"answer_correctness": 0.9}),
        ))
        db.commit()

    client = api_context["client"]
    member_headers = _headers(api_context["member"])
    owner_headers = _headers(api_context["owner"])
    list_url = f"/api/v1/workspaces/{api_context['workspace']}/evaluations"
    detail_url = "/api/v1/evaluations/http-owner-eval"
    export_url = detail_url + "/export"
    cancel_url = detail_url + "/cancel"
    compare_url = (
        f"/api/v1/workspaces/{api_context['workspace']}/evaluations/compare"
        "?run_a=http-owner-eval&run_b=http-owner-eval"
    )

    assert client.get(list_url, headers=member_headers).json() == []
    assert client.get(detail_url, headers=member_headers).status_code == 404
    assert client.get(export_url, headers=member_headers).status_code == 404
    assert client.post(cancel_url, headers=member_headers).status_code == 404
    assert client.get(compare_url, headers=member_headers).status_code == 404

    owner_runs = client.get(list_url, headers=owner_headers)
    assert owner_runs.status_code == 200
    assert [item["id"] for item in owner_runs.json()] == ["http-owner-eval"]
    owner_detail = client.get(detail_url, headers=owner_headers)
    assert owner_detail.status_code == 200
    assert "PRIVATE RESTRICTED EVIDENCE" in owner_detail.text

    # A run creator who later loses access to one of its source documents
    # must not retain access to persisted evaluation excerpts.
    with Session(api_context["engine"]) as db:
        db.add(DocumentPermission(
            document_id="http-restricted-doc",
            user_id=api_context["member"],
            permission="read",
        ))
        member_dataset = GoldenDataset(
            id="http-member-eval-dataset",
            workspace_id=api_context["workspace"],
            created_by=api_context["member"],
            name="Member restricted evaluation",
        )
        db.add(member_dataset)
        db.flush()
        db.add(EvaluationRun(
            id="http-member-eval",
            workspace_id=api_context["workspace"],
            dataset_id=member_dataset.id,
            created_by=api_context["member"],
            status="completed",
            document_ids_json=json.dumps(["http-restricted-doc"]),
        ))
        db.commit()

    member_detail_url = "/api/v1/evaluations/http-member-eval"
    assert client.get(member_detail_url, headers=member_headers).status_code == 200
    with Session(api_context["engine"]) as db:
        db.query(DocumentPermission).filter_by(
            document_id="http-restricted-doc",
            user_id=api_context["member"],
        ).delete()
        db.commit()
    assert client.get(member_detail_url, headers=member_headers).status_code == 404



def test_dataset_reference_evidence_requires_current_document_acl(api_context):
    client = api_context["client"]
    owner_headers = _headers(api_context["owner"])
    member_headers = _headers(api_context["member"])
    workspace_id = api_context["workspace"]

    created = client.post(
        f"/api/v1/workspaces/{workspace_id}/datasets",
        headers=owner_headers,
        json={"name": "Restricted evidence dataset", "description": "ACL regression"},
    )
    assert created.status_code == 200
    dataset_id = created.json()["id"]

    added = client.post(
        f"/api/v1/datasets/{dataset_id}/cases",
        headers=owner_headers,
        json={
            "question": "What is the restricted canonical content?",
            "reference_answer": "Restricted canonical content",
            "reference_chunk_ids": ["http-restricted-chunk"],
            "required_entities": [],
            "required_relations": [],
            "answerable": True,
            "category": "direct",
            "difficulty": "easy",
        },
    )
    assert added.status_code == 200

    # Workspace membership alone must not expose reference answers or chunk IDs.
    assert client.get(f"/api/v1/datasets/{dataset_id}", headers=member_headers).status_code == 404
    assert client.get(f"/api/v1/datasets/{dataset_id}/export", headers=member_headers).status_code == 404

    # Explicit read permission enables access; revocation must immediately
    # block both the live cases and historical immutable dataset versions.
    with Session(api_context["engine"]) as db:
        db.add(DocumentPermission(
            document_id="http-restricted-doc",
            user_id=api_context["member"],
            permission="read",
        ))
        db.commit()

    visible = client.get(f"/api/v1/datasets/{dataset_id}", headers=member_headers)
    assert visible.status_code == 200
    assert visible.json()["cases"][0]["reference_answer"] == "Restricted canonical content"
    assert client.get(f"/api/v1/datasets/{dataset_id}/export", headers=member_headers).status_code == 200
    assert client.get(
        f"/api/v1/datasets/{dataset_id}/versions/2",
        headers=member_headers,
    ).status_code == 200

    with Session(api_context["engine"]) as db:
        db.query(DocumentPermission).filter_by(
            document_id="http-restricted-doc",
            user_id=api_context["member"],
        ).delete()
        db.commit()

    assert client.get(f"/api/v1/datasets/{dataset_id}", headers=member_headers).status_code == 404
    assert client.get(f"/api/v1/datasets/{dataset_id}/export", headers=member_headers).status_code == 404
    assert client.get(
        f"/api/v1/datasets/{dataset_id}/versions/2",
        headers=member_headers,
    ).status_code == 404


def test_workspace_audit_is_restricted_to_workspace_owners_and_admins(api_context):
    client = api_context["client"]
    workspace_id = api_context["workspace"]
    member_headers = _headers(api_context["member"])
    owner_headers = _headers(api_context["owner"])

    with Session(api_context["engine"]) as db:
        db.add(AuditEvent(
            workspace_id=workspace_id,
            user_id=api_context["owner"],
            action="document.acl_revoked",
            resource_type="document",
            resource_id="http-restricted-doc",
            metadata_json=json.dumps({"target_user_id": api_context["member"]}),
        ))
        db.commit()

    audit_url = f"/api/v1/workspaces/{workspace_id}/audit"
    denied = client.get(audit_url, headers=member_headers)
    assert denied.status_code == 403
    assert "http-restricted-doc" not in denied.text
    assert "target_user_id" not in denied.text

    allowed = client.get(audit_url, headers=owner_headers)
    assert allowed.status_code == 200
    assert any(row["action"] == "document.acl_revoked" for row in allowed.json())

    # An explicitly assigned workspace admin receives the same audit capability.
    with Session(api_context["engine"]) as db:
        member = db.query(WorkspaceMember).filter_by(
            workspace_id=workspace_id,
            user_id=api_context["member"],
        ).one()
        member.role = "admin"
        db.commit()

    admin_response = client.get(audit_url, headers=member_headers)
    assert admin_response.status_code == 200
    assert any(row["resource_id"] == "http-restricted-doc" for row in admin_response.json())


def test_conversation_list_hides_owned_conversations_after_workspace_membership_revocation(api_context):
    with Session(api_context["engine"]) as db:
        departed_workspace = Workspace(
            id="http-departed-workspace",
            owner_id=api_context["owner"],
            name="Former workspace",
        )
        db.add(departed_workspace)
        db.flush()
        db.add(WorkspaceMember(
            workspace_id=departed_workspace.id,
            user_id=api_context["member"],
            role="member",
        ))
        db.add_all([
            Conversation(
                id="http-current-conversation",
                workspace_id=api_context["workspace"],
                user_id=api_context["member"],
                title="Current workspace conversation",
            ),
            Conversation(
                id="http-departed-conversation",
                workspace_id=departed_workspace.id,
                user_id=api_context["member"],
                title="Former workspace private title",
            ),
        ])
        db.flush()
        db.add(Message(
            id="http-departed-message",
            conversation_id="http-departed-conversation",
            role="assistant",
            content="Former workspace content",
        ))
        db.flush()
        membership = db.query(WorkspaceMember).filter_by(
            workspace_id=departed_workspace.id,
            user_id=api_context["member"],
        ).one()
        db.delete(membership)
        db.commit()

    response = api_context["client"].get(
        "/api/v1/conversations",
        headers=_headers(api_context["member"]),
    )

    assert response.status_code == 200
    payload = response.json()
    assert [item["id"] for item in payload] == ["http-current-conversation"]
    assert "Former workspace private title" not in response.text
    assert "http-departed-workspace" not in response.text


def test_conversation_history_revalidates_source_document_acl(api_context):
    client = api_context["client"]
    member_headers = _headers(api_context["member"])
    with Session(api_context["engine"]) as db:
        db.add(DocumentPermission(
            document_id="http-restricted-doc",
            user_id=api_context["member"],
            permission="read",
        ))
        db.add(Conversation(
            id="http-source-acl-conversation",
            workspace_id=api_context["workspace"],
            user_id=api_context["member"],
            title="Restricted evidence history",
        ))
        db.flush()
        db.add_all([
            Message(
                id="http-source-acl-user-message",
                conversation_id="http-source-acl-conversation",
                role="user",
                content="What does the restricted document say?",
            ),
            Message(
                id="http-source-acl-assistant-message",
                conversation_id="http-source-acl-conversation",
                role="assistant",
                content="PRIVATE RESTRICTED ANSWER",
                source_document_ids_json=json.dumps(["http-restricted-doc"]),
            ),
            Message(
                id="http-legacy-assistant-message",
                conversation_id="http-source-acl-conversation",
                role="assistant",
                content="LEGACY UNVERIFIED ANSWER",
            ),
        ])
        db.commit()

    detail_url = "/api/v1/conversations/http-source-acl-conversation"
    initially_visible = client.get(detail_url, headers=member_headers)
    assert initially_visible.status_code == 200
    assert "PRIVATE RESTRICTED ANSWER" in initially_visible.text
    assert "LEGACY UNVERIFIED ANSWER" not in initially_visible.text

    with Session(api_context["engine"]) as db:
        db.query(DocumentPermission).filter_by(
            document_id="http-restricted-doc",
            user_id=api_context["member"],
        ).delete()
        db.commit()

    after_revocation = client.get(detail_url, headers=member_headers)
    assert after_revocation.status_code == 200
    assert "PRIVATE RESTRICTED ANSWER" not in after_revocation.text
    assert "LEGACY UNVERIFIED ANSWER" not in after_revocation.text
    assert "What does the restricted document say?" in after_revocation.text


def test_cors_preflight_response_includes_baseline_security_headers(api_context):
    response = api_context["client"].options(
        "/api/v1/workspaces/http-workspace/chat",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert response.headers["Permissions-Policy"] == "camera=(), microphone=(), geolocation=()"


def test_cors_preflight_rejects_unapproved_method_and_header(api_context):
    client = api_context["client"]
    base_headers = {"Origin": "http://localhost:5173"}

    bad_method = client.options(
        "/api/v1/workspaces/http-workspace/chat",
        headers={**base_headers, "Access-Control-Request-Method": "TRACE"},
    )
    assert bad_method.status_code == 400

    bad_header = client.options(
        "/api/v1/workspaces/http-workspace/chat",
        headers={
            **base_headers,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-unapproved-header",
        },
    )
    assert bad_header.status_code == 400
