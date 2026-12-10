import time
from sqlalchemy import delete
from app.models.entities import Document, Chunk
from app.services.parser import parse_pdf
from app.services.chunker import chunk_pages
from app.services.vector_store import upsert_chunks, delete_document as delete_vectors
from app.services.graph_store import extract_claims, store_claims, delete_document_claims

def _progress(db, doc, stage, percent):
    doc.stage = stage
    doc.progress = max(0, min(99, int(percent)))
    db.commit()

def process_document(db, document_id: str):
    doc = db.get(Document, document_id)
    if not doc:
        return
    started = time.perf_counter()
    try:
        doc.status = "processing"; doc.stage = "parsing"; doc.progress = 2; doc.error = None
        db.commit()
        pages = parse_pdf(doc.file_path)
        doc.page_count = len(pages)
        _progress(db, doc, "chunking", 15)
        pieces = chunk_pages(pages)
        if not pieces:
            raise ValueError("Parser returned no chunks")
        # Re-index is idempotent: remove old DB/vector/graph artifacts before replacing.
        db.execute(delete(Chunk).where(Chunk.document_id == doc.id)); db.commit()
        try: delete_vectors(doc.id)
        except Exception: pass
        try: delete_document_claims(doc.id)
        except Exception: pass
        created = []
        for i, piece in enumerate(pieces):
            chunk = Chunk(document_id=doc.id, workspace_id=doc.workspace_id,
                          text=piece["text"], page_number=piece["page_number"])
            db.add(chunk); db.flush()
            created.append({"id": chunk.id, **piece})
            if i % max(1, len(pieces)//10) == 0:
                _progress(db, doc, "chunking", 15 + int(20 * (i+1)/len(pieces)))
        db.commit()
        _progress(db, doc, "embedding", 40)
        upsert_chunks(doc.workspace_id, doc.id, created)
        _progress(db, doc, "graph_extraction", 65)
        claim_count = 0
        extracted_entities = set()
        for i, item in enumerate(created):
            claims = extract_claims(item["text"])
            for claim in claims:
                subject = str(claim.get("subject", "")).strip()
                obj = str(claim.get("object", "")).strip()
                if subject: extracted_entities.add(subject)
                if obj: extracted_entities.add(obj)
            _, stored_relations = store_claims(doc.workspace_id, doc.id, item["id"], claims)
            claim_count += stored_relations
            if i % max(1, len(created)//10) == 0:
                _progress(db, doc, "graph_extraction", 65 + int(30 * (i+1)/len(created)))
        doc.status = "indexed"; doc.stage = "indexed"; doc.progress = 100
        doc.chunk_count = len(created); doc.token_count=sum(max(1,len(item["text"])//4) for item in created); doc.relation_count = claim_count
        doc.entity_count = len(extracted_entities)
        doc.duration_ms = int((time.perf_counter()-started)*1000)
        doc.error = None; db.commit()
    except Exception as exc:
        db.rollback()
        doc = db.get(Document, document_id)
        if doc:
            doc.status = "failed"; doc.stage = "failed"; doc.progress = 0
            doc.error = str(exc)[:2000]
            doc.duration_ms = int((time.perf_counter()-started)*1000)
            db.commit()
        raise
