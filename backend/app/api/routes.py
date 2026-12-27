import os, uuid, hashlib, time, json
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.security import get_current_user, require_document_access, hash_password, verify_password, create_access_token, create_mcp_access_token
from app.models.entities import User, Workspace, WorkspaceMember, Document, Chunk, Conversation, Message, AuditEvent
from app.schemas import RegisterRequest, LoginRequest, TokenResponse, WorkspaceCreate, WorkspaceResponse, ChatRequest, ChatResponse, Citation
from app.core.config import settings
from app.services.jobs import enqueue_ingestion
from app.services.query_service import query_service
from app.services.cleanup_outbox import add_cleanup_tasks

router = APIRouter()

def audit(db,user,workspace_id,action,resource_type,resource_id,metadata=None):
    db.add(AuditEvent(workspace_id=workspace_id,user_id=user.id,action=action,resource_type=resource_type,
        resource_id=str(resource_id),metadata_json=json.dumps(metadata or {})))

def require_workspace(db: Session, workspace_id: str, user: User):
    membership = db.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user.id))
    if not membership:
        raise HTTPException(404, "Workspace not found")
    return db.get(Workspace, workspace_id)

@router.post("/auth/register", response_model=TokenResponse)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    if db.scalar(select(User).where(User.email == payload.email.lower())):
        raise HTTPException(409, "Email already registered")
    user = User(email=payload.email.lower(), password_hash=hash_password(payload.password))
    db.add(user); db.commit(); db.refresh(user)
    return TokenResponse(access_token=create_access_token(user.id))

@router.post("/auth/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, "Invalid email or password")
    return TokenResponse(access_token=create_access_token(user.id))

@router.get("/auth/me")
def me(user: User = Depends(get_current_user)):
    return {"id": user.id, "email": user.email}

@router.post("/workspaces", response_model=WorkspaceResponse)
def create_workspace(payload: WorkspaceCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ws = Workspace(owner_id=user.id, name=payload.name)
    db.add(ws); db.flush()
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=user.id, role="owner"))
    db.flush(); audit(db,user,ws.id,"workspace.created","workspace",ws.id);db.commit(); db.refresh(ws)
    return WorkspaceResponse(id=ws.id, name=ws.name)

@router.get("/workspaces")
def list_workspaces(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.execute(select(Workspace).join(WorkspaceMember).where(WorkspaceMember.user_id == user.id)).scalars().all()
    return [{"id": w.id, "name": w.name} for w in rows]

@router.post("/workspaces/{workspace_id}/mcp-token", response_model=TokenResponse)
def issue_mcp_token(
    workspace_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_workspace(db, workspace_id, user)
    return TokenResponse(access_token=create_mcp_access_token(user.id, workspace_id))


@router.post("/workspaces/{workspace_id}/documents")
async def upload_document(workspace_id: str, file: UploadFile = File(...),
                          db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_workspace(db, workspace_id, user)
    if not file.filename or Path(file.filename).suffix.lower() != ".pdf":
        raise HTTPException(400, "Only PDF files are supported in this initial release")
    content = await file.read()
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, "File exceeds upload limit")
    if not content.startswith(b"%PDF"):
        raise HTTPException(400, "Invalid PDF signature")
    digest = hashlib.sha256(content).hexdigest()
    duplicate = db.scalar(select(Document).where(Document.workspace_id == workspace_id, Document.file_hash == digest))
    if duplicate:
        # A content hash is not an authorization shortcut. Do not disclose the
        # existence, identifier or processing state of an inaccessible document.
        try:
            require_document_access(db, duplicate, user, "read")
        except HTTPException:
            duplicate = None
        if duplicate:
            return {"document_id": duplicate.id, "status": duplicate.status, "duplicate": True}
    os.makedirs(settings.upload_dir, exist_ok=True)
    doc_id = str(uuid.uuid4())
    filename = Path(file.filename).name.replace("/", "_").replace(chr(92), "_")
    path = os.path.join(settings.upload_dir, f"{doc_id}_{filename}")
    with open(path, "wb") as handle:
        handle.write(content)
    doc = Document(id=doc_id, workspace_id=workspace_id, uploaded_by=user.id, filename=filename,
                   file_path=path, file_hash=digest, status="queued", file_size=len(content), stage="queued", progress=0)
    db.add(doc); db.commit()
    try:
        job=enqueue_ingestion(doc_id)
        doc.ingestion_job_id=job.id; db.commit()
    except Exception as exc:
        doc.status = "failed"; doc.stage = "queue_unavailable"; doc.error = f"Unable to enqueue ingestion: {exc}"[:2000]
        db.commit()
        raise HTTPException(503, "Ingestion queue is unavailable; use Retry after Redis/worker recovery")
    audit(db,user,workspace_id,"document.uploaded","document",doc_id,{"filename":filename,"file_size":len(content)});db.commit()
    return {"document_id": doc_id, "status": "queued", "duplicate": False}

@router.get("/workspaces/{workspace_id}/documents")
def list_documents(workspace_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_workspace(db, workspace_id, user)
    docs = db.scalars(select(Document).where(Document.workspace_id == workspace_id).order_by(Document.created_at.desc())).all()
    visible=[]
    for doc in docs:
        try: require_document_access(db,doc,user,"read"); visible.append(doc)
        except HTTPException: continue
    docs=visible
    return [{"id": d.id, "filename": d.filename, "access_mode": d.access_mode, "status": d.status, "stage": d.stage, "progress": d.progress, "file_size": d.file_size, "page_count": d.page_count, "chunk_count": d.chunk_count, "token_count": d.token_count, "entity_count": d.entity_count, "relation_count": d.relation_count, "duration_ms": d.duration_ms, "created_at": d.created_at, "updated_at": d.updated_at, "error": d.error} for d in docs]

@router.get("/documents/{document_id}")
def get_document(document_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    doc = db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    require_document_access(db,doc,user,"read")
    return {"id": doc.id, "filename": doc.filename, "access_mode": doc.access_mode, "status": doc.status, "stage": doc.stage, "progress": doc.progress, "file_size": doc.file_size, "page_count": doc.page_count, "chunk_count": doc.chunk_count, "token_count": doc.token_count, "entity_count": doc.entity_count, "relation_count": doc.relation_count, "duration_ms": doc.duration_ms, "error": doc.error}

@router.delete("/documents/{document_id}")
def remove_document(document_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    doc = db.get(Document, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    require_document_access(db,doc,user,"write")
    # Persist external-store cleanup intent in the same SQL transaction as
    # document deletion. Qdrant/Neo4j are not part of this transaction, so
    # best-effort synchronous deletes here could silently strand index data.
    chunk_ids = db.scalars(
        select(Chunk.id).where(Chunk.document_id == doc.id)
    ).all()
    add_cleanup_tasks(db, doc.id, doc.workspace_id, chunk_ids)
    file_path = doc.file_path
    audit(db,user,doc.workspace_id,"document.deleted","document",doc.id,{"filename":doc.filename})
    db.delete(doc)
    db.commit()

    # The database deletion is authoritative; remove the source file only
    # after commit so a SQL rollback cannot leave a live row without its file.
    try:
        os.remove(file_path)
    except FileNotFoundError:
        pass
    except OSError:
        # External file cleanup can be retried by the storage maintenance path.
        pass
    return {"deleted": True}

@router.post("/workspaces/{workspace_id}/chat", response_model=ChatResponse)
def chat(
    workspace_id: str,
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return query_service.execute(
        db,
        workspace_id=workspace_id,
        user=user,
        request=payload,
        persist_conversation=True,
    )

@router.get("/conversations")
def conversations(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    # Conversation ownership does not preserve access to a workspace after
    # membership is revoked. Keep this cross-workspace listing aligned with
    # the workspace-scoped list and conversation-detail authorization.
    rows = db.scalars(
        select(Conversation)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Conversation.workspace_id)
        .where(
            Conversation.user_id == user.id,
            WorkspaceMember.user_id == user.id,
        )
        .order_by(Conversation.created_at.desc())
    ).all()
    return [{"id": c.id, "workspace_id": c.workspace_id, "title": c.title} for c in rows]
