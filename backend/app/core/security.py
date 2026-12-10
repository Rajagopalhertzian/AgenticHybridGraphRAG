from datetime import datetime, timedelta, timezone
from jose import jwt, JWTError
from passlib.context import CryptContext
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.database import get_db
from app.models.entities import User, Workspace, WorkspaceMember, DocumentPermission

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

def hash_password(password: str) -> str:
    return pwd_context.hash(password)

def verify_password(password: str, hashed: str) -> bool:
    return pwd_context.verify(password, hashed)

def create_access_token(subject: str) -> str:
    expires = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    return jwt.encode({"sub": subject, "exp": expires}, settings.secret_key, algorithm="HS256")

def create_mcp_access_token(subject: str, workspace_id: str) -> str:
    expires = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    return jwt.encode(
        {"sub": subject, "workspace_id": workspace_id, "token_use": "mcp", "exp": expires},
        settings.secret_key,
        algorithm="HS256",
    )


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=["HS256"])
        user_id = payload.get("sub")
        if payload.get("token_use") == "mcp":
            raise ValueError("MCP-scoped tokens are not valid for REST authentication")
        if not user_id:
            raise ValueError("Missing subject")
    except (JWTError, ValueError):
        raise HTTPException(401, "Invalid authentication credentials")
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(401, "Invalid authentication credentials")
    return user

def require_document_access(db: Session, document, user: User, permission: str = "read"):
    member=db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id==document.workspace_id,
        WorkspaceMember.user_id==user.id))
    if not member:
        raise HTTPException(404,"Document not found")
    workspace=db.get(Workspace,document.workspace_id)
    if (document.access_mode!="restricted" and permission=="read") or document.uploaded_by==user.id or (workspace and workspace.owner_id==user.id):
        return document
    grant=db.scalar(select(DocumentPermission).where(DocumentPermission.document_id==document.id,
        DocumentPermission.user_id==user.id))
    allowed=bool(grant and (grant.permission=="admin" or (permission=="read" and grant.permission in {"read","write"} )
        or (permission=="write" and grant.permission=="write")))
    if not allowed:
        raise HTTPException(404,"Document not found")
    return document
