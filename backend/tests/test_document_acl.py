import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.core.database import Base
from app.models.entities import User, Workspace, WorkspaceMember, Document, DocumentPermission
from app.core.security import require_document_access

@pytest.fixture
def acl_db():
    engine=create_engine("sqlite://",connect_args={"check_same_thread":False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        owner=User(id="owner",email="owner@example.com",password_hash="x")
        member=User(id="member",email="member@example.com",password_hash="x")
        workspace=Workspace(id="ws",owner_id=owner.id,name="test")
        db.add_all([owner,member,workspace]);db.flush()
        db.add(WorkspaceMember(workspace_id="ws",user_id="owner",role="owner"))
        db.add(WorkspaceMember(workspace_id="ws",user_id="member",role="member"))
        doc=Document(id="doc",workspace_id="ws",uploaded_by="owner",filename="test.pdf",file_path="/tmp/test.pdf",
            file_hash="0"*64,status="indexed",access_mode="workspace")
        db.add(doc);db.commit()
        yield db,owner,member,doc
    engine.dispose()

def test_workspace_visibility_is_readable_but_not_writable_by_member(acl_db):
    db,owner,member,doc=acl_db
    assert require_document_access(db,doc,member,"read") is doc
    with pytest.raises(HTTPException) as exc:
        require_document_access(db,doc,member,"write")
    assert exc.value.status_code==404

def test_restricted_document_requires_explicit_grant(acl_db):
    db,owner,member,doc=acl_db
    doc.access_mode="restricted";db.commit()
    with pytest.raises(HTTPException):
        require_document_access(db,doc,member,"read")
    db.add(DocumentPermission(document_id=doc.id,user_id=member.id,permission="read"));db.commit()
    assert require_document_access(db,doc,member,"read") is doc
    with pytest.raises(HTTPException):
        require_document_access(db,doc,member,"write")
