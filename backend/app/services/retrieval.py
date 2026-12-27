import re
from rank_bm25 import BM25Okapi
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models.entities import Chunk, Document
from app.services import vector_store

def tokens(text: str):
    return re.findall(r"[a-zA-Z0-9_]+", text.lower())

def retrieve(db: Session, workspace_id: str, question: str, top_k: int = 6,
             mode: str = "hybrid", document_ids: list[str] | None = None, include_trace: bool = False):
    if mode not in {"vector", "hybrid"}:
        raise ValueError("retrieve mode must be vector or hybrid")
    dense = vector_store.search(workspace_id, question, limit=max(top_k * 3, 12),
                                document_ids=document_ids)
    conditions = [
        Chunk.workspace_id == workspace_id,
        Document.status == "indexed",
        (
            (Document.active_generation_id.is_not(None) & (Chunk.generation_id == Document.active_generation_id))
            | (Document.active_generation_id.is_(None) & Chunk.generation_id.is_(None))
        ),
    ]
    if document_ids is not None:
        conditions.append(Document.id.in_(document_ids))
    rows = db.execute(select(Chunk, Document).join(Document, Chunk.document_id == Document.id)
        .where(*conditions)).all()
    lexical = []
    if mode == "hybrid" and rows:
        chunks = [row[0] for row in rows]
        query_tokens = tokens(question)
        if query_tokens:
            bm25 = BM25Okapi([tokens(c.text) or ["_empty_"] for c in chunks])
            scores = bm25.get_scores(query_tokens)
            lexical = sorted(zip(chunks, scores), key=lambda pair: pair[1], reverse=True)[:top_k * 3]
    active_chunk_ids = {chunk.id for chunk, _ in rows}
    fused, payloads = {}, {}
    for rank, point in enumerate(dense, 1):
        p = point.payload or {}
        cid = str(p.get("chunk_id", point.id))
        # Ignore stale vector points left behind by a failed best-effort cleanup.
        if cid not in active_chunk_ids:
            continue
        fused[cid] = fused.get(cid, 0) + 1 / (60 + rank)
        payloads[cid] = {"chunk_id": cid, "text": p.get("text", ""),
            "page_number": p.get("page_number", 1), "document_id": p.get("document_id")}
    for rank, (chunk, _) in enumerate(lexical, 1):
        fused[chunk.id] = fused.get(chunk.id, 0) + 1 / (60 + rank)
        payloads[chunk.id] = {"chunk_id": chunk.id, "text": chunk.text,
            "page_number": chunk.page_number, "document_id": chunk.document_id}
    output = []
    for cid in sorted(fused, key=fused.get, reverse=True)[:top_k]:
        item = payloads[cid]
        doc = db.get(Document, item["document_id"]) if item["document_id"] else None
        if doc and doc.workspace_id == workspace_id and doc.status == "indexed" and (document_ids is None or doc.id in document_ids):
            item.update({"filename": doc.filename, "score": fused[cid]})
            output.append(item)
    if include_trace:
        return output, {"vector_candidates":[str((p.payload or {}).get("chunk_id",p.id)) for p in dense],
            "lexical_candidates":[str(chunk.id) for chunk,_ in lexical],
            "rrf_results":[{"chunk_id":item["chunk_id"],"rrf_score":item.get("score")} for item in output]}
    return output

def query_entities(question: str):
    stop = {"what", "where", "when", "who", "which", "how", "does", "did", "are", "the", "and", "for", "with", "from", "about", "tell", "show", "list"}
    words = re.findall(r"\b[a-z][a-z0-9_-]{2,}\b", question.lower())
    return list(dict.fromkeys(word for word in words if word not in stop))[:10]
