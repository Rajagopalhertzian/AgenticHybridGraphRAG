import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.core.security import require_document_access
from app.models.entities import (
    Document,
    DocumentPermission,
    User,
    Workspace,
    WorkspaceMember,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def make_user(db, email: str) -> User:
    user = User(email=email, password_hash="test-hash")
    db.add(user)
    db.flush()
    return user


def make_workspace(db, owner: User, member: User | None = None) -> Workspace:
    workspace = Workspace(owner_id=owner.id, name="test workspace")
    db.add(workspace)
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role="owner"))
    if member is not None:
        db.add(WorkspaceMember(workspace_id=workspace.id, user_id=member.id, role="member"))
    db.flush()
    return workspace


def make_document(db, workspace: Workspace, uploader: User, access_mode: str) -> Document:
    document = Document(
        workspace_id=workspace.id,
        uploaded_by=uploader.id,
        filename="test.pdf",
        file_path="/tmp/test.pdf",
        file_hash="test-hash",
        access_mode=access_mode,
    )
    db.add(document)
    db.flush()
    return document


def test_workspace_member_can_read_workspace_document(db):
    owner = make_user(db, "owner@example.test")
    member = make_user(db, "member@example.test")
    workspace = make_workspace(db, owner, member)
    document = make_document(db, workspace, owner, "workspace")

    assert require_document_access(db, document, member, "read") is document


def test_non_member_cannot_access_document(db):
    owner = make_user(db, "owner@example.test")
    outsider = make_user(db, "outsider@example.test")
    workspace = make_workspace(db, owner)
    document = make_document(db, workspace, owner, "workspace")

    with pytest.raises(HTTPException) as exc:
        require_document_access(db, document, outsider, "read")

    assert exc.value.status_code == 404


def test_workspace_member_without_grant_cannot_write_shared_document(db):
    owner = make_user(db, "owner@example.test")
    member = make_user(db, "member@example.test")
    workspace = make_workspace(db, owner, member)
    document = make_document(db, workspace, owner, "workspace")

    with pytest.raises(HTTPException) as exc:
        require_document_access(db, document, member, "write")

    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    ("permission", "requested", "allowed"),
    [
        ("read", "read", True),
        ("read", "write", False),
        ("write", "read", True),
        ("write", "write", True),
        ("admin", "read", True),
        ("admin", "write", True),
    ],
)
def test_restricted_document_permission_matrix(db, permission, requested, allowed):
    owner = make_user(db, "owner@example.test")
    member = make_user(db, "member@example.test")
    workspace = make_workspace(db, owner, member)
    document = make_document(db, workspace, owner, "restricted")
    db.add(
        DocumentPermission(
            document_id=document.id,
            user_id=member.id,
            permission=permission,
        )
    )
    db.flush()

    if allowed:
        assert require_document_access(db, document, member, requested) is document
    else:
        with pytest.raises(HTTPException) as exc:
            require_document_access(db, document, member, requested)
        assert exc.value.status_code == 404


def test_document_uploader_can_access_restricted_document(db):
    owner = make_user(db, "owner@example.test")
    workspace = make_workspace(db, owner)
    document = make_document(db, workspace, owner, "restricted")

    assert require_document_access(db, document, owner, "read") is document
    assert require_document_access(db, document, owner, "write") is document


def test_workspace_owner_can_access_restricted_document_uploaded_by_member(db):
    owner = make_user(db, "owner@example.test")
    uploader = make_user(db, "uploader@example.test")
    workspace = make_workspace(db, owner, uploader)
    document = make_document(db, workspace, uploader, "restricted")

    assert require_document_access(db, document, owner, "read") is document
    assert require_document_access(db, document, owner, "write") is document
