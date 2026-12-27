"""HTTP-level regression tests for document/workspace authorization boundaries.

These tests exercise FastAPI routes with a disposable SQLite database. External
retrieval backends are stubbed only where a route delegates to graph retrieval.
"""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import oauth2_scheme
from app.models.entities import Chunk, Document, User, Workspace, WorkspaceMember, IndexCleanupTask, AuditEvent
from app.main import app
import app.api.advanced_routes as advanced_routes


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



def test_cleanup_operations_are_workspace_admin_only(api_context):
    from datetime import datetime, timezone

    with Session(api_context["engine"]) as db:
        db.add_all([
            IndexCleanupTask(
                id="cleanup-dead-1", document_id="deleted-doc", workspace_id=api_context["workspace"],
                resource_type="vector", chunk_ids_json='["chunk-a"]', status="dead",
                attempts=8, next_attempt_at=datetime.now(timezone.utc), last_error="Qdrant unavailable",
            ),
            IndexCleanupTask(
                id="cleanup-pending-1", document_id="doc-2", workspace_id=api_context["workspace"],
                resource_type="graph", chunk_ids_json='["chunk-b"]', status="pending",
                attempts=1, next_attempt_at=datetime.now(timezone.utc),
            ),
        ])
        db.commit()

    client = api_context["client"]
    base = f"/api/v1/workspaces/{api_context['workspace']}/ops/cleanup"
    owner = client.get(base, headers=_headers(api_context["owner"]))
    assert owner.status_code == 200
    payload = owner.json()
    assert payload["counts"]["dead"]["total"] == 1
    assert payload["counts"]["pending"]["total"] == 1
    assert payload["dead_letter_count"] == 1

    tasks = client.get(base + "/tasks?status=dead", headers=_headers(api_context["owner"]))
    assert tasks.status_code == 200
    assert tasks.json()["total"] == 1
    assert tasks.json()["items"][0]["id"] == "cleanup-dead-1"

    assert client.get(base, headers=_headers(api_context["member"])).status_code == 403
    assert client.get(base, headers=_headers(api_context["outsider"])).status_code == 404


def test_workspace_admin_can_replay_dead_cleanup_task_with_audit(api_context, monkeypatch):
    from datetime import datetime, timezone

    monkeypatch.setattr("app.services.jobs.enqueue_cleanup_outbox", lambda: None)
    with Session(api_context["engine"]) as db:
        db.add(IndexCleanupTask(
            id="cleanup-dead-replay", document_id="deleted-doc", workspace_id=api_context["workspace"],
            resource_type="graph", chunk_ids_json='["chunk-a"]', status="dead",
            attempts=8, next_attempt_at=datetime.now(timezone.utc), last_error="Neo4j unavailable",
        ))
        db.commit()

    response = api_context["client"].post(
        f"/api/v1/workspaces/{api_context['workspace']}/ops/cleanup/tasks/cleanup-dead-replay/retry",
        headers=_headers(api_context["owner"]),
    )
    assert response.status_code == 200
    assert response.json() == {"id": "cleanup-dead-replay", "status": "pending", "attempts": 0}

    with Session(api_context["engine"]) as db:
        task = db.get(IndexCleanupTask, "cleanup-dead-replay")
        event = db.scalar(select(AuditEvent).where(AuditEvent.action == "cleanup_task.replayed"))
        assert task.status == "pending"
        assert task.attempts == 0
        assert task.last_error is None
        assert event is not None
        assert event.user_id == api_context["owner"]
