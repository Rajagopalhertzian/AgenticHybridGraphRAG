import time
from sqlalchemy import delete, select
from app.models.entities import Document, Chunk
from app.services.parser import parse_pdf
from app.services.chunker import chunk_pages
from app.services.vector_store import upsert_chunks, delete_chunks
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
    previous_status = doc.status
    previous_chunks = db.scalars(select(Chunk).where(Chunk.document_id == doc.id)).all()
    previous_chunk_ids = [chunk.id for chunk in previous_chunks]
    staged_chunk_ids = []
    was_indexed = previous_status == "indexed"
    try:
        # Keep an existing index queryable while its replacement is being built.
        if not was_indexed:
            doc.status = "processing"
        doc.stage = "parsing"; doc.progress = 2; doc.error = None
        db.commit()
        pages = parse_pdf(doc.file_path)
        doc.page_count = len(pages)
        _progress(db, doc, "chunking", 15)
        pieces = chunk_pages(pages)
        if not pieces:
            raise ValueError("Parser returned no chunks")

        # Build a separate set of chunk IDs. Existing DB/vector/graph artifacts
        # remain intact until the replacement has been fully written.
        created = []
        for i, piece in enumerate(pieces):
            chunk = Chunk(document_id=doc.id, workspace_id=doc.workspace_id,
                          text=piece["text"], page_number=piece["page_number"])
            db.add(chunk); db.flush()
            staged_chunk_ids.append(chunk.id)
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

        # Activate the replacement in SQL only after vector and graph writes
        # have succeeded. Then retire the old external artifacts by their IDs.
        if previous_chunk_ids:
            db.execute(delete(Chunk).where(Chunk.id.in_(previous_chunk_ids)))
        doc.status = "indexed"; doc.stage = "indexed"; doc.progress = 100
        doc.chunk_count = len(created)
        doc.token_count = sum(max(1, len(item["text"])//4) for item in created)
        doc.relation_count = claim_count
        doc.entity_count = len(extracted_entities)
        doc.duration_ms = int((time.perf_counter()-started)*1000)
        doc.error = None
        db.commit()

        # Cleanup is post-activation and best-effort: a cleanup outage must not
        # mark a successfully indexed replacement as failed.
        if previous_chunk_ids:
            try: delete_chunks(previous_chunk_ids)
            except Exception: pass
            try: delete_document_claims(doc.id, previous_chunk_ids)
            except Exception: pass
    except Exception as exc:
        db.rollback()
        # Compensate any partial writes for the staged generation. Never delete
        # the previous generation when a re-index attempt fails.
        if staged_chunk_ids:
            try: delete_chunks(staged_chunk_ids)
            except Exception: pass
            try: delete_document_claims(doc.id, staged_chunk_ids)
            except Exception: pass
            try:
                db.execute(delete(Chunk).where(Chunk.id.in_(staged_chunk_ids)))
                db.commit()
            except Exception:
                db.rollback()
        doc = db.get(Document, document_id)
        if doc:
            doc.status = "indexed" if was_indexed else "failed"
            doc.stage = "reindex_failed" if was_indexed else "failed"
            doc.progress = 100 if was_indexed else 0
            doc.error = str(exc)[:2000]
            doc.duration_ms = int((time.perf_counter()-started)*1000)
            db.commit()
        raise
