"""Durable Redis/RQ dispatch for ingestion and evaluation tasks."""
import uuid
from datetime import timedelta
from functools import lru_cache
from redis import Redis
from rq import Queue, Retry
from app.core.config import settings

@lru_cache
def redis_connection():
    return Redis.from_url(settings.redis_url, socket_connect_timeout=3, socket_timeout=5)

def job_queue(name: str = "hybridgraphrag"):
    return Queue(name, connection=redis_connection(), default_timeout=settings.job_timeout_seconds)

def evaluation_job_id(run_id: str) -> str:
    """Return the canonical RQ ID used by both dispatch and recovery."""
    return f"evaluation-{run_id}"

def enqueue_ingestion(document_id: str, *, retry: bool = False):
    queue = job_queue("ingestion")
    return queue.enqueue(
        "app.worker.process_document_job", document_id,
        job_id=f"ingest-{document_id}-{uuid.uuid4().hex}",
        job_timeout=settings.job_timeout_seconds,
        result_ttl=86400, failure_ttl=604800,
        retry=Retry(max=3, interval=[10, 30, 90]) if retry else None,
    )

def enqueue_evaluation(run_id: str):
    return job_queue("evaluation").enqueue(
        "app.worker.process_evaluation_job", run_id,
        job_id=evaluation_job_id(run_id), job_timeout=settings.evaluation_timeout_seconds,
        result_ttl=86400, failure_ttl=604800,
    )

def enqueue_cleanup_outbox(delay_seconds: int = 0):
    """Queue a bounded sweep; duplicate sweeps are safe because tasks are leased."""
    queue = job_queue("maintenance")
    kwargs = dict(
        job_id=f"cleanup-outbox-{uuid.uuid4().hex}",
        job_timeout=300,
        result_ttl=3600,
        failure_ttl=86400,
    )
    if delay_seconds > 0:
        return queue.enqueue_in(timedelta(seconds=delay_seconds), "app.worker.process_cleanup_outbox_job", **kwargs)
    return queue.enqueue("app.worker.process_cleanup_outbox_job", **kwargs)
