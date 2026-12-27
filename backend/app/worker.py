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
        return process_cleanup_outbox(db, limit=100)
    finally:
        db.close()
