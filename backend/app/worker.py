"""RQ worker entry points. Run with: rq worker ingestion evaluation"""
from app.core.database import SessionLocal
from app.services.ingestion import process_document
from app.models.entities import Document, EvaluationRun
from app.services.evaluation import run_evaluation

def process_document_job(document_id: str):
    db = SessionLocal()
    try:
        process_document(db, document_id)
    finally:
        db.close()
        try:
            from app.services.jobs import enqueue_cleanup_outbox
            enqueue_cleanup_outbox()
        except Exception:
            # Durable rows remain for the next startup or maintenance sweep.
            pass

def process_evaluation_job(run_id: str):
    db = SessionLocal()
    try:
        run = db.get(EvaluationRun, run_id)
        if run:
            run_evaluation(db, run)
    finally:
        db.close()

def process_cleanup_outbox_job():
    from app.services.cleanup_outbox import process_cleanup_outbox

    db = SessionLocal()
    try:
        result = process_cleanup_outbox(db, limit=100)
        if result["retrying"]:
            from app.services.jobs import enqueue_cleanup_outbox
            enqueue_cleanup_outbox(result["next_retry_seconds"] or 30)
        elif result["completed"] >= 100:
            from app.services.jobs import enqueue_cleanup_outbox
            enqueue_cleanup_outbox()
        return result
    finally:
        db.close()
