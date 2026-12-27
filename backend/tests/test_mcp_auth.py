from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import Base
from app.models.entities import User, Workspace, WorkspaceMember
from app.core.security import create_access_token, create_mcp_access_token
import app.mcp_server as mcp_server


def _context(headers=None):
    request = SimpleNamespace(headers=headers or {})
    return SimpleNamespace(request_context=SimpleNamespace(request=request))


def test_http_bearer_token_is_read_from_request_header(monkeypatch):
    monkeypatch.setenv("MCP_ACCESS_TOKEN", "stdio-token")
    ctx = _context({"authorization": "Bearer http-token"})
    assert mcp_server._bearer_token(ctx) == "http-token"


def test_http_request_without_bearer_never_falls_back_to_stdio_token(monkeypatch):
    monkeypatch.setenv("MCP_ACCESS_TOKEN", "stdio-token")
    assert mcp_server._bearer_token(_context()) == ""
    assert mcp_server._bearer_token(_context({"authorization": "Basic abc"})) == ""


def test_stdio_token_comes_only_from_server_environment(monkeypatch):
    monkeypatch.setenv("MCP_ACCESS_TOKEN", "stdio-token")
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=None))
    assert mcp_server._bearer_token(ctx) == "stdio-token"


def test_authenticated_session_resolves_user_and_workspace_from_scoped_jwt(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as setup:
        setup.add(User(id="mcp-user", email="mcp@example.com", password_hash="x"))
        setup.add(Workspace(id="mcp-workspace", owner_id="mcp-user", name="MCP test"))
        setup.flush()
        setup.add(WorkspaceMember(workspace_id="mcp-workspace", user_id="mcp-user", role="owner"))
        setup.commit()

    monkeypatch.setattr(mcp_server, "SessionLocal", lambda: Session(engine))
    token = create_mcp_access_token("mcp-user", "mcp-workspace")
    ctx = _context({"authorization": f"Bearer {token}"})
    with mcp_server._authenticated_session(ctx) as (db, user, workspace_id):
        assert user.id == "mcp-user"
        assert workspace_id == "mcp-workspace"
        assert db.get(Workspace, workspace_id) is not None
    engine.dispose()


def test_authenticated_session_rejects_missing_or_invalid_token():
    ctx = _context()
    with pytest.raises(ValueError, match="Authentication required"):
        with mcp_server._authenticated_session(ctx):
            pass

    invalid = _context({"authorization": "Bearer not-a-jwt"})
    with pytest.raises(ValueError, match="Invalid or expired"):
        with mcp_server._authenticated_session(invalid):
            pass



def test_authenticated_session_rejects_general_rest_token():
    rest_token = create_access_token("mcp-user")
    ctx = _context({"authorization": f"Bearer {rest_token}"})
    with pytest.raises(ValueError, match="workspace-scoped MCP token"):
        with mcp_server._authenticated_session(ctx):
            pass


def test_only_four_read_only_tools_are_registered_without_identity_arguments():
    tools = mcp_server.mcp._tool_manager.list_tools()
    assert {tool.name for tool in tools} == {
        "ask_knowledge_base",
        "retrieve_evidence",
        "get_document_metadata",
        "get_document_excerpt",
    }
    for tool in tools:
        properties = tool.parameters.get("properties", {})
        assert not {"user_id", "workspace_id", "tenant_id", "access_token"} & set(properties)
        assert tool.annotations is not None
        assert tool.annotations.readOnlyHint is True


def test_authenticated_session_rechecks_membership_on_every_connection(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as setup:
        setup.add(User(id="revoked-user", email="revoked@example.com", password_hash="x"))
        setup.add(Workspace(id="revoked-workspace", owner_id="revoked-user", name="MCP test"))
        setup.flush()
        membership = WorkspaceMember(workspace_id="revoked-workspace", user_id="revoked-user", role="owner")
        setup.add(membership)
        setup.commit()

    monkeypatch.setattr(mcp_server, "SessionLocal", lambda: Session(engine))
    token = create_mcp_access_token("revoked-user", "revoked-workspace")
    ctx = _context({"authorization": f"Bearer {token}"})
    with mcp_server._authenticated_session(ctx):
        pass

    with Session(engine) as setup:
        setup.query(WorkspaceMember).filter_by(
            workspace_id="revoked-workspace", user_id="revoked-user"
        ).delete()
        setup.commit()

    with pytest.raises(ValueError, match="Invalid or expired"):
        with mcp_server._authenticated_session(ctx):
            pass
    engine.dispose()



def test_mcp_tools_enforce_restricted_document_acl_across_all_operations(monkeypatch):
    from fastapi import HTTPException
    from app.models.entities import Chunk, Document
    from app.core.security import create_mcp_access_token
    import app.services.query_service as query_module

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as setup:
        owner = User(id="acl-owner", email="acl-owner@example.com", password_hash="x")
        member = User(id="acl-member", email="acl-member@example.com", password_hash="x")
        workspace = Workspace(id="acl-workspace", owner_id=owner.id, name="ACL test")
        setup.add_all([owner, member, workspace])
        setup.flush()
        setup.add_all([
            WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role="owner"),
            WorkspaceMember(workspace_id=workspace.id, user_id=member.id, role="member"),
        ])
        public_doc = Document(
            id="mcp-public-doc", workspace_id=workspace.id, uploaded_by=owner.id,
            filename="public.pdf", file_path="/tmp/public.pdf", file_hash="a" * 64,
            status="indexed", access_mode="workspace",
        )
        restricted_doc = Document(
            id="mcp-restricted-doc", workspace_id=workspace.id, uploaded_by=owner.id,
            filename="restricted.pdf", file_path="/tmp/restricted.pdf", file_hash="b" * 64,
            status="indexed", access_mode="restricted",
        )
        setup.add_all([public_doc, restricted_doc])
        setup.flush()
        public_chunk = Chunk(
            id="mcp-public-chunk", document_id=public_doc.id, workspace_id=workspace.id,
            text="Authorized public evidence.", page_number=1,
        )
        restricted_chunk = Chunk(
            id="mcp-restricted-chunk", document_id=restricted_doc.id, workspace_id=workspace.id,
            text="Private restricted evidence.", page_number=2,
        )
        setup.add_all([public_chunk, restricted_chunk])
        setup.commit()

    monkeypatch.setattr(mcp_server, "SessionLocal", lambda: Session(engine))
    monkeypatch.setattr(
        query_module,
        "retrieve",
        lambda *args, **kwargs: (
            [
                {"chunk_id": "mcp-public-chunk", "document_id": "mcp-public-doc"},
                {"chunk_id": "mcp-restricted-chunk", "document_id": "mcp-restricted-doc"},
            ],
            {},
        ),
    )
    monkeypatch.setattr(
        query_module, "generate_answer",
        lambda *args, **kwargs: "The public source supports this answer. [S1]",
    )
    token = create_mcp_access_token("acl-member", "acl-workspace")
    ctx = _context({"authorization": f"Bearer {token}"})

    with pytest.raises(HTTPException) as metadata_error:
        mcp_server.get_document_metadata("mcp-restricted-doc", ctx=ctx)
    assert getattr(metadata_error.value, "status_code", None) == 404

    with pytest.raises(HTTPException) as excerpt_error:
        mcp_server.get_document_excerpt("mcp-restricted-doc", ctx=ctx)
    assert getattr(excerpt_error.value, "status_code", None) == 404

    evidence = mcp_server.retrieve_evidence(
        "Summarize the indexed material", retrieval_mode="vector", ctx=ctx
    )
    assert [item["document_id"] for item in evidence["evidence"]] == ["mcp-public-doc"]
    assert "Private restricted evidence." not in str(evidence)

    answer = mcp_server.ask_knowledge_base(
        "Summarize the indexed material", retrieval_mode="vector", ctx=ctx
    )
    assert answer["answer"] == "The public source supports this answer. [S1]"
    assert all(item["document_id"] != "mcp-restricted-doc" for item in answer["citations"])
    assert "restricted.pdf" not in str(answer)

    engine.dispose()


def test_authenticated_session_rejects_expired_mcp_token():
    from datetime import datetime, timedelta, timezone
    from jose import jwt

    expired = jwt.encode(
        {
            "sub": "expired-user",
            "workspace_id": "expired-workspace",
            "token_use": "mcp",
            "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
        },
        settings.secret_key,
        algorithm="HS256",
    )
    ctx = _context({"authorization": f"Bearer {expired}"})
    with pytest.raises(ValueError, match="Invalid or expired"):
        with mcp_server._authenticated_session(ctx):
            pass


def test_authenticated_session_rejects_mcp_token_for_workspace_without_membership(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as setup:
        setup.add(User(id="scope-user", email="scope@example.com", password_hash="x"))
        setup.add(Workspace(id="member-workspace", owner_id="scope-user", name="Member workspace"))
        setup.add(User(id="other-owner", email="other-owner@example.com", password_hash="x"))
        setup.add(Workspace(id="other-workspace", owner_id="other-owner", name="Other workspace"))
        setup.flush()
        setup.add(
            WorkspaceMember(
                workspace_id="member-workspace",
                user_id="scope-user",
                role="owner",
            )
        )
        setup.commit()

    monkeypatch.setattr(mcp_server, "SessionLocal", lambda: Session(engine))
    token = create_mcp_access_token("scope-user", "other-workspace")
    ctx = _context({"authorization": f"Bearer {token}"})

    with pytest.raises(ValueError, match="Invalid or expired"):
        with mcp_server._authenticated_session(ctx):
            pass
    engine.dispose()
