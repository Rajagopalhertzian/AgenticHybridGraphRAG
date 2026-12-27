import csv, io, json, uuid
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Response
from fastapi.responses import FileResponse
from sqlalchemy import select, delete, update
from sqlalchemy.orm import Session
from rq.job import Job
from app.core.database import get_db
from app.core.security import get_current_user, require_document_access
from app.core.config import settings
from app.models.entities import (User, Workspace, WorkspaceMember, Document, DocumentPermission, AuditEvent, Chunk, Conversation,
    Message, GoldenDataset, GoldenDatasetVersion, GoldenCase, EvaluationRun, EvaluationResult, AnswerFeedback)
from app.schemas import DatasetCreate, GoldenCaseCreate, EvaluationCreate, FeedbackCreate, ConversationUpdate, DocumentPermissionCreate
from app.services.jobs import enqueue_ingestion, job_queue
from app.services.graph_store import graph_search
from app.services.retrieval import query_entities

router=APIRouter()

def validate_reference_chunks(db,d,user,chunk_ids):
    if not chunk_ids:return
    chunks=db.scalars(select(Chunk).where(Chunk.id.in_(set(chunk_ids)))).all()
    if len(chunks)!=len(set(chunk_ids)):raise HTTPException(422,"Reference evidence includes an unknown chunk")
    for chunk in chunks:
        doc=db.get(Document,chunk.document_id)
        if not doc or doc.workspace_id!=d.workspace_id or doc.status!="indexed":raise HTTPException(422,"Reference chunk must belong to an indexed document in this dataset workspace")
        require_document_access(db,doc,user,"read")

def snapshot_dataset(db,d,user):
    cases=db.scalars(select(GoldenCase).where(GoldenCase.dataset_id==d.id).order_by(GoldenCase.created_at)).all()
    snapshot=[{"id":x.id,"question":x.question,"reference_answer":x.reference_answer,
        "reference_chunk_ids":json.loads(x.reference_chunk_ids_json or "[]"),
        "required_entities":json.loads(x.required_entities_json or "[]"),
        "required_relations":json.loads(x.required_relations_json or "[]"),
        "answerable":x.answerable,"category":x.category,"difficulty":x.difficulty} for x in cases]
    db.add(GoldenDatasetVersion(dataset_id=d.id,version=d.version,snapshot_json=json.dumps(snapshot),created_by=user.id))
    return snapshot

def audit(db,user,workspace_id,action,resource_type,resource_id,metadata=None):
    db.add(AuditEvent(workspace_id=workspace_id,user_id=user.id,action=action,resource_type=resource_type,
        resource_id=str(resource_id),metadata_json=json.dumps(metadata or {})))

def workspace_or_404(db, workspace_id, user):
    member=db.scalar(select(WorkspaceMember.id).where(WorkspaceMember.workspace_id==workspace_id,
        WorkspaceMember.user_id==user.id))
    if not member: raise HTTPException(404,"Workspace not found")
    return db.get(Workspace,workspace_id)

def require_workspace_admin(db, workspace_id, user):
    """Allow security-audit access only to workspace owners and admins."""
    workspace = workspace_or_404(db, workspace_id, user)
    member = db.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.user_id == user.id,
    ))
    if not workspace or (
        workspace.owner_id != user.id and (not member or member.role not in {"owner", "admin"})
    ):
        raise HTTPException(403, "Workspace owner or admin role required")
    return workspace

def owned_document(db, document_id, user):
    doc=db.get(Document,document_id)
    if not doc: raise HTTPException(404,"Document not found")
    require_document_access(db,doc,user,"read")
    return doc

def owned_dataset(db, dataset_id, user):
    dataset=db.get(GoldenDataset,dataset_id)
    if not dataset: raise HTTPException(404,"Dataset not found")
    workspace_or_404(db,dataset.workspace_id,user)

    # Golden cases and immutable versions can contain reference answers and
    # chunk IDs from restricted documents. Re-check current ACLs before any
    # read, export, mutation, or evaluation can consume those snapshots.
    reference_ids = set()
    cases = db.scalars(select(GoldenCase).where(GoldenCase.dataset_id == dataset.id)).all()
    for case in cases:
        try:
            ids = json.loads(case.reference_chunk_ids_json or "[]")
        except (TypeError, ValueError):
            raise HTTPException(404, "Dataset not found") from None
        if not isinstance(ids, list) or any(not isinstance(value, str) or not value.strip() for value in ids):
            raise HTTPException(404, "Dataset not found")
        reference_ids.update(ids)

    versions = db.scalars(select(GoldenDatasetVersion).where(
        GoldenDatasetVersion.dataset_id == dataset.id
    )).all()
    for version in versions:
        try:
            snapshot = json.loads(version.snapshot_json or "[]")
        except (TypeError, ValueError):
            raise HTTPException(404, "Dataset not found") from None
        if not isinstance(snapshot, list):
            raise HTTPException(404, "Dataset not found")
        for item in snapshot:
            if not isinstance(item, dict):
                raise HTTPException(404, "Dataset not found")
            ids = item.get("reference_chunk_ids", [])
            if not isinstance(ids, list) or any(not isinstance(value, str) or not value.strip() for value in ids):
                raise HTTPException(404, "Dataset not found")
            reference_ids.update(ids)

    if reference_ids:
        chunks = db.scalars(select(Chunk).where(Chunk.id.in_(reference_ids))).all()
        if len(chunks) != len(reference_ids):
            raise HTTPException(404, "Dataset not found")
        for chunk in chunks:
            document = db.get(Document, chunk.document_id)
            if not document or document.workspace_id != dataset.workspace_id:
                raise HTTPException(404, "Dataset not found")
            try:
                require_document_access(db, document, user, "read")
            except HTTPException:
                raise HTTPException(404, "Dataset not found") from None
    return dataset



def owned_evaluation_run(db, run_id, user):
    """Return an evaluation only to its creator while its source ACLs remain valid.

    Evaluation results persist generated answers and source excerpts. Workspace
    membership alone is insufficient to disclose those artifacts because a run
    may have been created against restricted documents.
    """
    run = db.scalar(select(EvaluationRun).where(
        EvaluationRun.id == run_id,
        EvaluationRun.created_by == user.id,
    ))
    if not run:
        raise HTTPException(404, "Evaluation not found")
    workspace_or_404(db, run.workspace_id, user)
    try:
        document_ids = json.loads(run.document_ids_json or "[]")
    except (TypeError, ValueError):
        raise HTTPException(404, "Evaluation not found") from None
    if not isinstance(document_ids, list) or any(
        not isinstance(document_id, str) or not document_id.strip()
        for document_id in document_ids
    ):
        raise HTTPException(404, "Evaluation not found")
    for document_id in set(document_ids):
        document = db.get(Document, document_id)
        if not document or document.workspace_id != run.workspace_id:
            raise HTTPException(404, "Evaluation not found")
        try:
            require_document_access(db, document, user, "read")
        except HTTPException:
            raise HTTPException(404, "Evaluation not found") from None
    return run

@router.patch("/documents/{document_id}")
def rename_document(document_id:str, payload:dict, db:Session=Depends(get_db), user:User=Depends(get_current_user)):
    doc=owned_document(db,document_id,user)
    require_document_access(db,doc,user,"write")
    workspace=db.get(Workspace,doc.workspace_id)
    if doc.uploaded_by!=user.id and (not workspace or workspace.owner_id!=user.id): raise HTTPException(403,"Only document owner/uploader can manage document settings")
    name=str(payload.get("filename","")).strip()
    if not name or len(name)>255: raise HTTPException(422,"filename must be 1–255 characters")
    doc.filename=Path(name).name
    access_mode=payload.get("access_mode")
    if access_mode is not None:
        if access_mode not in {"workspace","restricted"}: raise HTTPException(422,"access_mode must be workspace or restricted")
        doc.access_mode=access_mode
    db.commit(); audit(db,user,doc.workspace_id,"document.updated","document",doc.id,{"access_mode":doc.access_mode}); db.commit()
    return {"id":doc.id,"filename":doc.filename}

@router.post("/documents/{document_id}/retry")
def retry_document(document_id:str, db:Session=Depends(get_db), user:User=Depends(get_current_user)):
    doc=owned_document(db,document_id,user)
    require_document_access(db,doc,user,"write")
    if doc.status=="processing": raise HTTPException(409,"Document is already processing")
    doc.status="queued"; doc.stage="queued"; doc.progress=0; doc.error=None; db.commit()
    try:
        job=enqueue_ingestion(doc.id,retry=True); doc.ingestion_job_id=job.id; db.commit()
    except Exception as exc:
        doc.status="failed"; doc.stage="queue_unavailable"; doc.error=str(exc)[:2000]; db.commit()
        raise HTTPException(503,"Ingestion queue unavailable")
    audit(db,user,doc.workspace_id,"document.requeued","document",doc.id);db.commit()
    return {"id":doc.id,"status":"queued"}

@router.post("/documents/{document_id}/reindex")
def reindex_document(document_id:str, db:Session=Depends(get_db), user:User=Depends(get_current_user)):
    return retry_document(document_id,db,user)

@router.get("/documents/{document_id}/preview")
def preview_document(document_id:str, db:Session=Depends(get_db), user:User=Depends(get_current_user)):
    doc=owned_document(db,document_id,user)
    if not Path(doc.file_path).exists(): raise HTTPException(404,"Stored PDF is missing")
    return FileResponse(doc.file_path,media_type="application/pdf",filename=doc.filename)

@router.get("/documents/{document_id}/chunks")
def document_chunks(document_id:str, db:Session=Depends(get_db), user:User=Depends(get_current_user)):
    doc=owned_document(db,document_id,user)
    chunks=db.scalars(select(Chunk).where(Chunk.document_id==doc.id).order_by(Chunk.page_number,Chunk.id)).all()
    return [{"id":c.id,"page_number":c.page_number,"text":c.text} for c in chunks]

@router.get("/workspaces/{workspace_id}/graph")
def workspace_graph(workspace_id:str, document_id:str|None=None, q:str|None=None, depth:int=2,
                    db:Session=Depends(get_db), user:User=Depends(get_current_user)):
    workspace_or_404(db,workspace_id,user)
    if document_id:
        doc=owned_document(db,document_id,user)
        if doc.workspace_id!=workspace_id: raise HTTPException(404,"Document not found")
        require_document_access(db,doc,user,"read")
        if doc.status!="indexed": raise HTTPException(409,"Graph is available only after document indexing completes")
    names=query_entities(q) if q else []
    indexed_docs=db.scalars(select(Document).where(Document.workspace_id==workspace_id,Document.status=="indexed")).all()
    indexed=[]
    for indexed_doc in indexed_docs:
        try: require_document_access(db,indexed_doc,user,"read"); indexed.append(indexed_doc.id)
        except HTTPException: continue
    scope=[document_id] if document_id else indexed
    claims=graph_search(workspace_id,names,limit=300,document_ids=scope,depth=depth)
    if not claims:
        return {"nodes":[],"edges":[],"message":"No graph claims match this workspace or document yet."}
    nodes={}
    edges=[]
    for claim in claims:
        for name in (claim.get("subject"),claim.get("object")):
            if name: nodes[name]={"id":name,"label":name,"source_document_id":claim.get("document_id"),"source_chunk_id":claim.get("chunk_id")}
        edges.append({"id":f'{claim.get("chunk_id")}:{claim.get("subject")}:{claim.get("predicate")}:{claim.get("object")}',
          "source":claim.get("subject"),"target":claim.get("object"),"label":claim.get("predicate"),
          "document_id":claim.get("document_id"),"chunk_id":claim.get("chunk_id")})
    return {"nodes":list(nodes.values()),"edges":edges}

@router.get("/workspaces/{workspace_id}/conversations")
def list_workspace_conversations(workspace_id:str, db:Session=Depends(get_db), user:User=Depends(get_current_user)):
    workspace_or_404(db,workspace_id,user)
    rows=db.scalars(select(Conversation).where(Conversation.workspace_id==workspace_id,
        Conversation.user_id==user.id).order_by(Conversation.created_at.desc())).all()
    return [{"id":c.id,"title":c.title,"created_at":c.created_at} for c in rows]

@router.get("/conversations/{conversation_id}")
def conversation_detail(conversation_id:str, db:Session=Depends(get_db), user:User=Depends(get_current_user)):
    c=db.get(Conversation,conversation_id)
    if not c or c.user_id!=user.id: raise HTTPException(404,"Conversation not found")
    workspace_or_404(db,c.workspace_id,user)
    msgs=db.scalars(select(Message).where(Message.conversation_id==c.id).order_by(Message.created_at)).all()
    visible_messages=[]
    for message in msgs:
        if message.role == "assistant":
            # Legacy assistant messages have no trustworthy provenance. Hide
            # them rather than assume they contain no restricted source data.
            try:
                source_ids=json.loads(message.source_document_ids_json) if message.source_document_ids_json is not None else None
            except (TypeError, ValueError):
                source_ids=None
            if not isinstance(source_ids,list) or any(not isinstance(value,str) or not value.strip() for value in source_ids):
                continue
            authorized=True
            for document_id in set(source_ids):
                document=db.get(Document,document_id)
                if not document or document.workspace_id!=c.workspace_id:
                    authorized=False
                    break
                try:
                    require_document_access(db,document,user,"read")
                except HTTPException:
                    authorized=False
                    break
            if not authorized:
                continue
        visible_messages.append({"id":message.id,"role":message.role,"content":message.content,"created_at":message.created_at})
    return {"id":c.id,"title":c.title,"messages":visible_messages}

@router.patch("/conversations/{conversation_id}")
def rename_conversation(conversation_id:str,payload:ConversationUpdate,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    c=db.get(Conversation,conversation_id)
    if not c or c.user_id!=user.id: raise HTTPException(404,"Conversation not found")
    workspace_or_404(db,c.workspace_id,user); c.title=payload.title.strip(); db.commit()
    return {"id":c.id,"title":c.title}

@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    c=db.get(Conversation,conversation_id)
    if not c or c.user_id!=user.id: raise HTTPException(404,"Conversation not found")
    workspace_or_404(db,c.workspace_id,user)
    message_ids=db.scalars(select(Message.id).where(Message.conversation_id==c.id)).all()
    if message_ids: db.execute(update(AnswerFeedback).where(AnswerFeedback.message_id.in_(message_ids)).values(message_id=None))
    db.delete(c); db.commit()
    return {"deleted":True}

@router.post("/feedback")
def create_feedback(payload:FeedbackCreate,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    workspace_or_404(db,payload.workspace_id,user)
    if payload.message_id:
        msg=db.get(Message,payload.message_id)
        conv=db.get(Conversation,msg.conversation_id) if msg else None
        if not conv or conv.workspace_id!=payload.workspace_id or conv.user_id!=user.id:
            raise HTTPException(404,"Message not found")
    row=AnswerFeedback(workspace_id=payload.workspace_id,user_id=user.id,message_id=payload.message_id,
        rating=payload.rating,reason=payload.reason)
    db.add(row); db.commit(); return {"id":row.id,"saved":True}

@router.post("/workspaces/{workspace_id}/datasets")
def create_dataset(workspace_id:str,payload:DatasetCreate,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    workspace_or_404(db,workspace_id,user)
    d=GoldenDataset(workspace_id=workspace_id,created_by=user.id,name=payload.name,description=payload.description)
    db.add(d); db.flush(); snapshot_dataset(db,d,user);audit(db,user,workspace_id,"dataset.created","dataset",d.id);db.commit(); return {"id":d.id,"name":d.name,"version":d.version,"case_count":0}

@router.get("/workspaces/{workspace_id}/datasets")
def list_datasets(workspace_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    workspace_or_404(db,workspace_id,user)
    rows=db.scalars(select(GoldenDataset).where(GoldenDataset.workspace_id==workspace_id).order_by(GoldenDataset.created_at.desc())).all()
    return [{"id":d.id,"name":d.name,"version":d.version,"description":d.description,
        "case_count":len(d.cases),"created_at":d.created_at} for d in rows]

@router.get("/datasets/{dataset_id}")
def get_dataset(dataset_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    d=owned_dataset(db,dataset_id,user)
    cases=db.scalars(select(GoldenCase).where(GoldenCase.dataset_id==d.id).order_by(GoldenCase.created_at)).all()
    return {"id":d.id,"name":d.name,"description":d.description,"version":d.version,
        "cases":[{"id":x.id,"question":x.question,"reference_answer":x.reference_answer,
        "reference_chunk_ids":json.loads(x.reference_chunk_ids_json),"required_entities":json.loads(x.required_entities_json),
        "required_relations":json.loads(x.required_relations_json),"answerable":x.answerable,
        "category":x.category,"difficulty":x.difficulty} for x in cases]}

@router.post("/datasets/{dataset_id}/cases")
def add_case(dataset_id:str,payload:GoldenCaseCreate,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    d=owned_dataset(db,dataset_id,user)
    validate_reference_chunks(db,d,user,payload.reference_chunk_ids)
    case=GoldenCase(dataset_id=d.id,question=payload.question,reference_answer=payload.reference_answer,
        reference_chunk_ids_json=json.dumps(payload.reference_chunk_ids),required_entities_json=json.dumps(payload.required_entities),
        required_relations_json=json.dumps(payload.required_relations),answerable=payload.answerable,
        category=payload.category,difficulty=payload.difficulty)
    db.add(case); db.flush(); d.version+=1; snapshot_dataset(db,d,user);audit(db,user,d.workspace_id,"dataset.case_added","golden_case",case.id,{"dataset_id":d.id});db.commit()
    return {"id":case.id,"dataset_version":d.version}

@router.delete("/datasets/{dataset_id}/cases/{case_id}")
def delete_case(dataset_id:str,case_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    d=owned_dataset(db,dataset_id,user); case=db.get(GoldenCase,case_id)
    if not case or case.dataset_id!=d.id: raise HTTPException(404,"Case not found")
    db.delete(case); d.version+=1; snapshot_dataset(db,d,user);audit(db,user,d.workspace_id,"dataset.case_deleted","golden_case",case_id,{"dataset_id":d.id});db.commit(); return {"deleted":True,"version":d.version}

@router.post("/datasets/{dataset_id}/import")
async def import_cases(dataset_id:str,file:UploadFile=File(...),db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    d=owned_dataset(db,dataset_id,user); raw=(await file.read()).decode("utf-8-sig")
    if file.filename and file.filename.lower().endswith(".csv"):
        records=list(csv.DictReader(io.StringIO(raw)))
    else:
        records=[json.loads(line) for line in raw.splitlines() if line.strip()]
    if len(records)>5000: raise HTTPException(413,"Import limited to 5,000 test cases")
    added=0
    for row in records:
        q=str(row.get("question","")).strip()
        if not q: continue
        def arr(key):
            val=row.get(key,[])
            return json.loads(val) if isinstance(val,str) and val.startswith("[") else (val if isinstance(val,list) else [])
        reference_ids=arr("reference_chunk_ids");validate_reference_chunks(db,d,user,reference_ids)
        db.add(GoldenCase(dataset_id=d.id,question=q,reference_answer=str(row.get("reference_answer","")),
            reference_chunk_ids_json=json.dumps(reference_ids),required_entities_json=json.dumps(arr("required_entities")),
            required_relations_json=json.dumps(arr("required_relations")),answerable=str(row.get("answerable","true")).lower()!="false",
            category=str(row.get("category","direct")),difficulty=str(row.get("difficulty","medium"))))
        added+=1
    d.version+=1; snapshot_dataset(db,d,user);audit(db,user,d.workspace_id,"dataset.imported","dataset",d.id,{"count":added});db.commit(); return {"imported":added,"version":d.version}

@router.get("/datasets/{dataset_id}/export")
def export_dataset(dataset_id:str,format:str="jsonl",db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    d=owned_dataset(db,dataset_id,user)
    cases=db.scalars(select(GoldenCase).where(GoldenCase.dataset_id==d.id)).all()
    records=[{"question":x.question,"reference_answer":x.reference_answer,"reference_chunk_ids":json.loads(x.reference_chunk_ids_json),
        "required_entities":json.loads(x.required_entities_json),"required_relations":json.loads(x.required_relations_json),
        "answerable":x.answerable,"category":x.category,"difficulty":x.difficulty} for x in cases]
    if format=="csv":
        buf=io.StringIO(); writer=csv.DictWriter(buf,fieldnames=records[0].keys() if records else ["question"]); writer.writeheader(); writer.writerows(records)
        return Response(buf.getvalue(),media_type="text/csv",headers={"Content-Disposition":f'attachment; filename="{d.name}.csv"'})
    if format!="jsonl": raise HTTPException(400,"format must be jsonl or csv")
    body="\n".join(json.dumps(x,ensure_ascii=False) for x in records)
    return Response(body,media_type="application/x-ndjson",headers={"Content-Disposition":f'attachment; filename="{d.name}.jsonl"'})

@router.post("/workspaces/{workspace_id}/evaluations")
def start_evaluation(workspace_id:str,payload:EvaluationCreate,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    workspace_or_404(db,workspace_id,user); d=owned_dataset(db,payload.dataset_id,user)
    if d.workspace_id!=workspace_id: raise HTTPException(400,"Dataset belongs to another workspace")
    indexed_docs=db.scalars(select(Document).where(Document.workspace_id==workspace_id,Document.status=="indexed")).all()
    indexed_ids=[]
    for doc in indexed_docs:
        try: require_document_access(db,doc,user,"read");indexed_ids.append(doc.id)
        except HTTPException: continue
    if payload.document_ids and not set(payload.document_ids).issubset(set(indexed_ids)): raise HTTPException(400,"Evaluation document filter contains non-indexed or unauthorized documents")
    eval_document_ids=payload.document_ids if payload.document_ids else indexed_ids
    chosen_version=payload.dataset_version or d.version
    snapshot=db.scalar(select(GoldenDatasetVersion).where(GoldenDatasetVersion.dataset_id==d.id,GoldenDatasetVersion.version==chosen_version))
    if not snapshot: raise HTTPException(404,"Requested dataset version does not exist")
    run=EvaluationRun(workspace_id=workspace_id,dataset_id=d.id,created_by=user.id,top_k=payload.top_k,
        document_ids_json=json.dumps(eval_document_ids),model_name=settings.groq_model,
        dataset_version=chosen_version,dataset_snapshot_json=snapshot.snapshot_json,build_version=settings.code_version,
        retriever_config_json=json.dumps({"top_k":payload.top_k,"graph_depth":2,"fusion":"rrf","rrf_k":60,"document_filter":eval_document_ids}))
    db.add(run); db.flush();audit(db,user,workspace_id,"evaluation.created","evaluation",run.id,{"dataset_id":d.id,"dataset_version":chosen_version});db.commit()
    try: enqueue_evaluation(run.id)
    except Exception as exc:
        run.status="failed"; run.error=f"Queue unavailable: {exc}"[:2000]; db.commit()
        raise HTTPException(503,"Evaluation queue unavailable")
    return {"id":run.id,"status":"queued","dataset_version":chosen_version,"model":run.model_name,"build_version":run.build_version,"prompt_version":run.prompt_version}

@router.get("/workspaces/{workspace_id}/evaluations")
def list_evaluations(workspace_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    workspace_or_404(db,workspace_id,user)
    runs=db.scalars(select(EvaluationRun).where(
        EvaluationRun.workspace_id==workspace_id,
        EvaluationRun.created_by==user.id,
    ).order_by(EvaluationRun.created_at.desc())).all()
    visible_runs=[]
    for run in runs:
        try:
            owned_evaluation_run(db,run.id,user)
        except HTTPException:
            continue
        visible_runs.append(run)
    return [{"id":r.id,"dataset_id":r.dataset_id,"status":r.status,"progress":r.progress,"current_case":r.current_case,"total_cases":r.total_cases,"dataset_version":r.dataset_version,"summary":json.loads(r.summary_json),"error":r.error,"created_at":r.created_at} for r in visible_runs]

@router.get("/evaluations/{run_id}")
def evaluation_detail(run_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    run=owned_evaluation_run(db,run_id,user)
    results=db.scalars(select(EvaluationResult).where(EvaluationResult.run_id==run.id)).all()
    return {"id":run.id,"status":run.status,"progress":run.progress,"current_case":run.current_case,"total_cases":run.total_cases,"summary":json.loads(run.summary_json),"error":run.error,"dataset_version":run.dataset_version,"model":run.model_name,"prompt_version":run.prompt_version,
        "retriever_config":json.loads(run.retriever_config_json),"build_version":run.build_version,
        "created_at":run.created_at,"started_at":run.started_at,"finished_at":run.finished_at,
        "results":[{"case_id":r.case_id,"question":r.question,"reference_answer":r.reference_answer,"actual_answer":r.answer,"mode":r.retrieval_mode,"retrieved_chunk_ids":json.loads(r.retrieved_chunk_ids_json),
        "evidence":json.loads(r.evidence_json),"metrics":json.loads(r.metrics_json),"latency_ms":r.latency_ms} for r in results]}

@router.post("/evaluations/{run_id}/cancel")
def cancel_evaluation(run_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    run=owned_evaluation_run(db,run_id,user)
    if run.status in {"queued","running"}:
        try:
            job=Job.fetch(f"evaluation:{run.id}",connection=job_queue("evaluation").connection)
            job.cancel()
        except Exception: pass
        run.status="cancelled";audit(db,user,run.workspace_id,"evaluation.cancelled","evaluation",run.id);db.commit()
    return {"id":run.id,"status":run.status}

@router.get("/evaluations/{run_id}/export")
def export_evaluation(run_id:str,format:str="json",db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    run=owned_evaluation_run(db,run_id,user)
    results=db.scalars(select(EvaluationResult).where(EvaluationResult.run_id==run.id)).all()
    payload={"run":{"id":run.id,"status":run.status,"dataset_id":run.dataset_id,"dataset_version":run.dataset_version,
        "model":run.model_name,"prompt_version":run.prompt_version,"build_version":run.build_version,
        "retriever_config":json.loads(run.retriever_config_json),"summary":json.loads(run.summary_json)},
        "results":[{"case_id":r.case_id,"question":r.question,"mode":r.retrieval_mode,"retrieved_chunk_ids":json.loads(r.retrieved_chunk_ids_json),
        "metrics":json.loads(r.metrics_json),"evidence":json.loads(r.evidence_json),"latency_ms":r.latency_ms} for r in results]}
    if format=="json":
        return Response(json.dumps(payload,indent=2),media_type="application/json",
            headers={"Content-Disposition":f'attachment; filename="evaluation-{run.id}.json"'})
    if format!="csv": raise HTTPException(400,"format must be json or csv")
    rows=[{"case_id":r.case_id,"question":r.question,"reference_answer":r.reference_answer,"actual_answer":r.answer,"mode":r.retrieval_mode,"latency_ms":r.latency_ms,
        **json.loads(r.metrics_json)} for r in results]
    flattened=[]
    for row in rows:
        base={k:v for k,v in row.items() if k not in {"ragas","graph_specific"}}
        for group in ("ragas","graph_specific"):
            for metric,value in row.get(group,{}).items(): base[group+"_"+metric]=value
        flattened.append(base)
    fields=list(dict.fromkeys(key for row in flattened for key in row))
    output=io.StringIO();writer=csv.DictWriter(output,fieldnames=fields);writer.writeheader();writer.writerows(flattened)
    return Response(output.getvalue(),media_type="text/csv",
        headers={"Content-Disposition":f'attachment; filename="evaluation-{run.id}.csv"'})

def can_manage_document(db,doc,user):
    workspace=db.get(Workspace,doc.workspace_id)
    return doc.uploaded_by==user.id or bool(workspace and workspace.owner_id==user.id)

@router.get("/documents/{document_id}/permissions")
def list_document_permissions(document_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    doc=owned_document(db,document_id,user)
    if not can_manage_document(db,doc,user): raise HTTPException(403,"Only document owner/uploader can view ACL grants")
    grants=db.scalars(select(DocumentPermission).where(DocumentPermission.document_id==doc.id)).all()
    return [{"user_id":g.user_id,"permission":g.permission,"created_at":g.created_at} for g in grants]

@router.post("/documents/{document_id}/permissions")
def grant_document_permission(document_id:str,payload:DocumentPermissionCreate,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    doc=owned_document(db,document_id,user)
    if not can_manage_document(db,doc,user): raise HTTPException(403,"Only document owner/uploader can manage ACL grants")
    member=db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id==doc.workspace_id,WorkspaceMember.user_id==payload.user_id))
    if not member: raise HTTPException(404,"User is not a member of this workspace")
    grant=db.scalar(select(DocumentPermission).where(DocumentPermission.document_id==doc.id,DocumentPermission.user_id==payload.user_id))
    if grant: grant.permission=payload.permission
    else: db.add(DocumentPermission(document_id=doc.id,user_id=payload.user_id,permission=payload.permission))
    doc.access_mode="restricted";audit(db,user,doc.workspace_id,"document.acl_granted","document",doc.id,{"target_user_id":payload.user_id,"permission":payload.permission});db.commit()
    return {"document_id":doc.id,"user_id":payload.user_id,"permission":payload.permission,"access_mode":doc.access_mode}

@router.delete("/documents/{document_id}/permissions/{target_user_id}")
def revoke_document_permission(document_id:str,target_user_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    doc=owned_document(db,document_id,user)
    if not can_manage_document(db,doc,user): raise HTTPException(403,"Only document owner/uploader can manage ACL grants")
    grant=db.scalar(select(DocumentPermission).where(DocumentPermission.document_id==doc.id,DocumentPermission.user_id==target_user_id))
    if grant: db.delete(grant)
    audit(db,user,doc.workspace_id,"document.acl_revoked","document",doc.id,{"target_user_id":target_user_id});db.commit()
    return {"revoked":True}

@router.get("/workspaces/{workspace_id}/audit")
def workspace_audit(workspace_id:str,limit:int=100,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    require_workspace_admin(db,workspace_id,user)
    rows=db.scalars(select(AuditEvent).where(AuditEvent.workspace_id==workspace_id).order_by(AuditEvent.created_at.desc()).limit(max(1,min(limit,500)))).all()
    return [{"id":e.id,"user_id":e.user_id,"action":e.action,"resource_type":e.resource_type,"resource_id":e.resource_id,
        "metadata":json.loads(e.metadata_json),"created_at":e.created_at} for e in rows]


@router.get("/datasets/{dataset_id}/versions")
def list_dataset_versions(dataset_id:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    d=owned_dataset(db,dataset_id,user)
    versions=db.scalars(select(GoldenDatasetVersion).where(GoldenDatasetVersion.dataset_id==d.id).order_by(GoldenDatasetVersion.version.desc())).all()
    return [{"version":v.version,"case_count":len(json.loads(v.snapshot_json)),"created_at":v.created_at} for v in versions]

@router.get("/datasets/{dataset_id}/versions/{version}")
def dataset_version_detail(dataset_id:str,version:int,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    d=owned_dataset(db,dataset_id,user)
    snapshot=db.scalar(select(GoldenDatasetVersion).where(GoldenDatasetVersion.dataset_id==d.id,GoldenDatasetVersion.version==version))
    if not snapshot: raise HTTPException(404,"Dataset version not found")
    return {"dataset_id":d.id,"version":version,"cases":json.loads(snapshot.snapshot_json)}

@router.get("/workspaces/{workspace_id}/evaluations/compare")
def compare_evaluations(workspace_id:str,run_a:str,run_b:str,db:Session=Depends(get_db),user:User=Depends(get_current_user)):
    workspace_or_404(db,workspace_id,user)
    a=owned_evaluation_run(db,run_a,user);b=owned_evaluation_run(db,run_b,user)
    if a.workspace_id!=workspace_id or b.workspace_id!=workspace_id:
        raise HTTPException(404,"Evaluation run not found in this workspace")
    sa=json.loads(a.summary_json or "{}");sb=json.loads(b.summary_json or "{}")
    comparison={}
    for mode in ("vector","graph","hybrid"):
        comparison[mode]={}
        latency_a=sa.get(mode,{}).get("mean_latency_ms");latency_b=sb.get(mode,{}).get("mean_latency_ms")
        comparison[mode]["latency_ms"]={"run_a":latency_a,"run_b":latency_b,"delta_b_minus_a":latency_b-latency_a if isinstance(latency_a,(int,float)) and isinstance(latency_b,(int,float)) else None}
        for section in ("deterministic_metrics","ragas_metrics"):
            comparison[mode][section]={}
            ma=sa.get(mode,{}).get(section,{});mb=sb.get(mode,{}).get(section,{})
            keys=set(ma)|set(mb)
            for key in keys:
                va=ma.get(key);vb=mb.get(key)
                if section=="deterministic_metrics":
                    va=va.get("mean") if isinstance(va,dict) else va
                    vb=vb.get("mean") if isinstance(vb,dict) else vb
                else:
                    va=va.get("mean") if isinstance(va,dict) else va
                    vb=vb.get("mean") if isinstance(vb,dict) else vb
                comparison[mode][section][key]={"run_a":va,"run_b":vb,
                    "delta_b_minus_a":(vb-va) if isinstance(va,(int,float)) and isinstance(vb,(int,float)) else None}
    return {"run_a":{"id":a.id,"dataset_version":a.dataset_version,"status":a.status},
        "run_b":{"id":b.id,"dataset_version":b.dataset_version,"status":b.status},"comparison":comparison}
