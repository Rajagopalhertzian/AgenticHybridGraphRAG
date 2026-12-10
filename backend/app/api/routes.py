import os, uuid, hashlib, time, json
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.security import get_current_user, require_document_access, hash_password, verify_password, create_access_token
from app.models.entities import User, Workspace, WorkspaceMember, Document, Chunk, Conversation, Message, AuditEvent
from app.schemas import RegisterRequest, LoginRequest, TokenResponse, WorkspaceCreate, WorkspaceResponse, ChatRequest, ChatResponse, Citation
from app.core.config import settings
from app.services.jobs import enqueue_ingestion
from app.services.retrieval import retrieve, query_entities
from app.services.graph_store import graph_search, delete_document_claims
from app.services.generation import generate_answer
from app.services.vector_store import delete_document as delete_vectors
from app.agentic.input_policy import assess_user_input
from app.agentic.planner import build_query_plan
from app.agentic.policy import authorize_plan
from app.agentic.evidence import validate_citation_labels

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
    try: delete_vectors(doc.id)
    except Exception: pass
    try: delete_document_claims(doc.id)
    except Exception: pass
    if os.path.exists(doc.file_path): os.remove(doc.file_path)
    audit(db,user,doc.workspace_id,"document.deleted","document",doc.id,{"filename":doc.filename})
    db.delete(doc); db.commit()
    return {"deleted": True}

@router.post("/workspaces/{workspace_id}/chat", response_model=ChatResponse)
def chat(workspace_id: str, payload: ChatRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    started = time.perf_counter()
    assessment = assess_user_input(payload.question)
    if not assessment.allowed:
        raise HTTPException(400, {"code": assessment.reason_code, "message": "The question is empty, too long, or contains unsupported control characters."})
    question = assessment.normalized_text
    plan = build_query_plan(question, requested_mode=payload.retrieval_mode,
        requested_top_k=payload.top_k, requested_graph_depth=payload.graph_depth,
        suspicious_instruction=assessment.suspicious_instruction)
    decision = authorize_plan(plan)
    if not decision.allowed:
        raise HTTPException(422, {"status": decision.status, "code": decision.reason_code, "message": decision.user_message})
    effective_mode = plan.retrieval_strategy.value
    require_workspace(db, workspace_id, user)
    indexed_docs = db.scalars(select(Document).where(Document.workspace_id == workspace_id, Document.status == "indexed")).all()
    allowed_ids=[]
    for document in indexed_docs:
        try: require_document_access(db,document,user,"read"); allowed_ids.append(document.id)
        except HTTPException: continue
    if payload.document_ids:
        if not set(payload.document_ids).issubset(set(allowed_ids)):
            raise HTTPException(400, "One or more selected documents are not indexed or permitted in this workspace")
        allowed_ids=payload.document_ids
    retrieval_details={}
    if effective_mode=="graph": evidence=[]
    else: evidence,retrieval_details=retrieve(db,workspace_id,question,plan.top_k,
        mode="vector" if effective_mode=="vector" else "hybrid",document_ids=allowed_ids,include_trace=True)
    claims = []
    if effective_mode in {"graph", "hybrid"}:
        try:
            claims = graph_search(workspace_id, query_entities(question), document_ids=allowed_ids, depth=payload.graph_depth)
        except Exception:
            claims = []
    if effective_mode == "graph":
        evidence = []
    answer = generate_answer(question, evidence, claims)
    citations = [Citation(citation_type="vector",citation_label=f"S{i}",document_id=e["document_id"],
        filename=e["filename"],page_number=e["page_number"],chunk_id=e["chunk_id"],quote=e["text"][:500])
        for i,e in enumerate(evidence,1)]
    graph_evidence = []
    for claim in claims:
        doc=db.get(Document,claim.get("document_id"))
        chunk=db.get(Chunk,claim.get("chunk_id"))
        if doc and chunk and chunk.document_id==doc.id and doc.status=="indexed" and doc.workspace_id==workspace_id:
            graph_evidence.append({"subject":claim.get("subject"),"predicate":claim.get("predicate"),
                "object":claim.get("object"),"document_id":doc.id,"filename":doc.filename,
                "page_number":chunk.page_number,"chunk_id":chunk.id,"path_entities":claim.get("path_entities",[]),
                "hop_count":claim.get("hop_count",1)})
            citations.append(Citation(citation_type="graph",citation_label=f"G{len(graph_evidence)}",
                document_id=doc.id,filename=doc.filename,page_number=chunk.page_number,chunk_id=chunk.id,
                quote=f'{claim.get("subject")} —{claim.get("predicate")}→ {claim.get("object")}'))
    valid_labels = {f"S{i}" for i in range(1, len(evidence) + 1)}
    valid_labels.update(f"G{i}" for i in range(1, len(graph_evidence) + 1))
    answer, invalid_citations = validate_citation_labels(answer, valid_labels)
    if payload.conversation_id:
        conversation = db.get(Conversation, payload.conversation_id)
        if not conversation or conversation.workspace_id != workspace_id or conversation.user_id != user.id:
            raise HTTPException(404, "Conversation not found")
    else:
        conversation = Conversation(workspace_id=workspace_id, user_id=user.id, title=question[:100])
        db.add(conversation); db.flush()
    db.add(Message(conversation_id=conversation.id, role="user", content=question))
    assistant_message=Message(conversation_id=conversation.id, role="assistant", content=answer)
    db.add(assistant_message); db.flush()
    audit(db,user,workspace_id,"chat.answered","conversation",conversation.id,{"retrieval_mode":payload.retrieval_mode,"source_count":len(evidence)+len(graph_evidence)})
    db.commit(); db.refresh(assistant_message)
    context_chars=sum(len(x.get("text","")) for x in evidence)+sum(len(str(x)) for x in graph_evidence)
    trace={"mode":effective_mode,"workspace_id":workspace_id,"document_filter":allowed_ids,"graph_depth":plan.graph_depth,
        "vector_candidates":retrieval_details.get("vector_candidates",[]),
        "lexical_candidates":retrieval_details.get("lexical_candidates",[]),
        "rrf_results":retrieval_details.get("rrf_results",[]),
        "graph_claims":graph_evidence,"final_context_sources":len(evidence)+len(graph_evidence),
        "estimated_context_tokens":context_chars//4,"query_plan":plan.model_dump(mode="json"),"policy_reason":decision.reason_code,"invalid_citation_labels":invalid_citations,"latency_ms":round((time.perf_counter()-started)*1000,2)}
    strategy=([effective_mode] if effective_mode=="graph" else
        ["dense"]+(["bm25"] if effective_mode=="hybrid" else [])+(["graph"] if claims else []))
    return ChatResponse(answer=answer,strategy=strategy,citations=citations,
        evidence_quality="supported" if (evidence or claims) else "insufficient_evidence",
        conversation_id=conversation.id,message_id=assistant_message.id,graph_evidence=graph_evidence,retrieval_trace=trace)

@router.get("/conversations")
def conversations(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.scalars(select(Conversation).where(Conversation.user_id == user.id).order_by(Conversation.created_at.desc())).all()
    return [{"id": c.id, "workspace_id": c.workspace_id, "title": c.title} for c in rows]
