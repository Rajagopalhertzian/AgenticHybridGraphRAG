import time
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import delete, select

from app.models.entities import Document, Chunk, IndexGeneration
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
    previous_generation_id = doc.active_generation_id
    if previous_generation_id:
        previous_chunks = db.scalars(
            select(Chunk).where(
                Chunk.document_id == doc.id,
                Chunk.generation_id == previous_generation_id,
            )
        ).all()
    else:
        # Compatibility for newly uploaded documents and pre-migration test data.
        previous_chunks = db.scalars(
            select(Chunk).where(
                Chunk.document_id == doc.id,
                Chunk.generation_id.is_(None),
            )
        ).all()
    previous_chunk_ids = [chunk.id for chunk in previous_chunks]
    staged_chunk_ids = []
    generation_id = str(uuid4())
    was_indexed = previous_status == "indexed" and bool(previous_generation_id or previous_chunk_ids)

    generation = IndexGeneration(
        id=generation_id,
        document_id=doc.id,
        workspace_id=doc.workspace_id,
        status="staging",
    )
    db.add(generation)
    try:
        if not was_indexed:
            doc.status = "processing"
        doc.stage = "parsing"
        doc.progress = 2
        doc.error = None
        db.commit()

        pages = parse_pdf(doc.file_path)
        doc.page_count = len(pages)
        _progress(db, doc, "chunking", 15)
        pieces = chunk_pages(pages)
        if not pieces:
            raise ValueError("Parser returned no chunks")

        created = []
        for i, piece in enumerate(pieces):
            chunk = Chunk(
                document_id=doc.id,
                workspace_id=doc.workspace_id,
                generation_id=generation_id,
                text=piece["text"],
                page_number=piece["page_number"],
            )
            db.add(chunk)
            db.flush()
            staged_chunk_ids.append(chunk.id)
            created.append({"id": chunk.id, "generation_id": generation_id, **piece})
            if i % max(1, len(pieces) // 10) == 0:
                _progress(db, doc, "chunking", 15 + int(20 * (i + 1) / len(pieces)))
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
                if subject:
                    extracted_entities.add(subject)
                if obj:
                    extracted_entities.add(obj)
            _, stored_relations = store_claims(
                doc.workspace_id, doc.id, item["id"], claims
            )
            claim_count += stored_relations
            if i % max(1, len(created) // 10) == 0:
                _progress(db, doc, "graph_extraction", 65 + int(30 * (i + 1) / len(created)))

        # Serialize the pointer switch per document. If two re-index jobs overlap,
        # the second activation retires whichever generation is active at commit
        # time, not merely the generation that was active when that job started.
        activation_doc = db.scalar(
            select(Document).where(Document.id == document_id).with_for_update()
        )
        if not activation_doc:
            raise ValueError("Document disappeared before generation activation")
        current_generation_id = activation_doc.active_generation_id
        if current_generation_id:
            retired_chunk_ids = db.scalars(
                select(Chunk.id).where(
                    Chunk.document_id == document_id,
                    Chunk.generation_id == current_generation_id,
                )
            ).all()
        else:
            retired_chunk_ids = db.scalars(
                select(Chunk.id).where(
                    Chunk.document_id == document_id,
                    Chunk.generation_id.is_(None),
                )
            ).all()

        now = datetime.now(timezone.utc)
        active_generations = db.scalars(
            select(IndexGeneration).where(
                IndexGeneration.document_id == document_id,
                IndexGeneration.status == "active",
            )
        ).all()
        for active_generation in active_generations:
            active_generation.status = "retired"
            active_generation.retired_at = now
        generation.status = "active"
        generation.chunk_count = len(created)
        generation.activated_at = now
        generation.error = None
        activation_doc.active_generation_id = generation_id
        activation_doc.status = "indexed"
        activation_doc.stage = "indexed"
        activation_doc.progress = 100
        activation_doc.chunk_count = len(created)
        activation_doc.token_count = sum(max(1, len(item["text"]) // 4) for item in created)
        activation_doc.relation_count = claim_count
        activation_doc.entity_count = len(extracted_entities)
        activation_doc.duration_ms = int((time.perf_counter() - started) * 1000)
        activation_doc.error = None
        db.commit()

        # Retire the generation that was active at the serialized switch.
        # Historical SQL chunks remain; stale vector/graph evidence is filtered.
        if retired_chunk_ids:
            try:
                delete_chunks(retired_chunk_ids)
            except Exception:
                pass
            try:
                delete_document_claims(document_id, retired_chunk_ids)
            except Exception:
                pass

    except Exception as exc:
        db.rollback()
        # Remove only the failed generation's staged artifacts. Never change the
        # active-generation pointer or delete the previous generation on failure.
        if staged_chunk_ids:
            try:
                delete_chunks(staged_chunk_ids)
            except Exception:
                pass
            try:
                delete_document_claims(doc.id, staged_chunk_ids)
            except Exception:
                pass
            try:
                db.execute(delete(Chunk).where(Chunk.id.in_(staged_chunk_ids)))
                db.commit()
            except Exception:
                db.rollback()

        doc = db.get(Document, document_id)
        failed_generation = db.get(IndexGeneration, generation_id)
        if failed_generation:
            failed_generation.status = "failed"
            failed_generation.error = str(exc)[:2000]
        if doc:
            doc.status = "indexed" if was_indexed else "failed"
            doc.stage = "reindex_failed" if was_indexed else "failed"
            doc.progress = 100 if was_indexed else 0
            doc.error = str(exc)[:2000]
            doc.duration_ms = int((time.perf_counter() - started) * 1000)
        db.commit()
        raise
