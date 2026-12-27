import asyncio
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from sqlalchemy import text
from app.core.config import settings
from app.core.database import Base, engine, SessionLocal, assert_database_schema_current
from app.models.entities import Document, EvaluationRun, IndexCleanupTask
from sqlalchemy import select, or_
from rq.job import Job
from app.services.jobs import job_queue, enqueue_ingestion, enqueue_evaluation, evaluation_job_id
from app.core.observability import observability_middleware, rate_limit_middleware, security_headers_middleware, metrics_response
from app.models import entities
from app.api.routes import router
from app.api.advanced_routes import router as advanced_router
from app.api.feedback_analytics import router as feedback_analytics_router
from app.services.vector_store import ensure_collection
from app.services.jobs import redis_connection, enqueue_cleanup_outbox
from app.mcp_server import mcp, mcp_http_app


@asynccontextmanager
async def lifespan(app: FastAPI):
    production = settings.environment.lower() == "production"
    if production:
        # Production schema changes are exclusively managed by the Alembic
        # entrypoint. Never let ORM create_all conceal a missing migration.
        with engine.connect() as connection:
            assert_database_schema_current(connection)
    else:
        # Test/development SQLite convenience; production must use migrations.
        Base.metadata.create_all(bind=engine)

    app.state.startup_recovery_errors = []
    for attempt in range(10):
        try:
            ensure_collection()
            app.state.qdrant_error = None
            break
        except Exception:
            app.state.qdrant_error = "unavailable"
            if attempt < 9:
                await asyncio.sleep(2)

    # Recover interrupted jobs. Production fails startup if durable recovery
    # cannot be completed; readiness must not advertise a partially recovered API.
    db = SessionLocal()
    try:
        pending = db.scalars(
            select(Document).where(Document.status.in_(["queued", "processing"]))
        ).all()
        for doc in pending:
            try:
                job = (
                    Job.fetch(doc.ingestion_job_id, connection=job_queue("ingestion").connection)
                    if doc.ingestion_job_id else None
                )
                state = job.get_status(refresh=True).value if job else "missing"
                if state in {"queued", "started", "deferred", "scheduled"}:
                    continue
            except Exception:
                state = "missing"
            doc.status = "queued"
            doc.stage = "queued"
            doc.progress = 0
            job = enqueue_ingestion(doc.id, retry=True)
            doc.ingestion_job_id = job.id
            db.commit()
    except Exception:
        app.state.startup_recovery_errors.append("ingestion")
    try:
        cleanup_cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
        pending_cleanup = db.scalar(
            select(IndexCleanupTask.id).where(
                or_(
                    IndexCleanupTask.status == "pending",
                    (IndexCleanupTask.status == "processing") & (IndexCleanupTask.locked_at <= cleanup_cutoff),
                )
            ).limit(1)
        )
        if pending_cleanup:
            enqueue_cleanup_outbox()
    except Exception:
        app.state.startup_recovery_errors.append("cleanup")
    try:
        runs = db.scalars(select(EvaluationRun).where(EvaluationRun.status.in_(["queued", "running"]))).all()
        for run in runs:
            try:
                job = Job.fetch(evaluation_job_id(run.id), connection=job_queue("evaluation").connection)
                state = job.get_status(refresh=True).value
                if state in {"queued", "started", "deferred", "scheduled"}:
                    continue
                job.delete()
            except Exception:
                state = "missing"
            run.status = "queued"
            run.error = "Recovered after worker interruption"
            db.commit()
            enqueue_evaluation(run.id)
    except Exception:
        app.state.startup_recovery_errors.append("evaluation")
    finally:
        db.close()

    if production and app.state.startup_recovery_errors:
        failed = ", ".join(sorted(set(app.state.startup_recovery_errors)))
        raise RuntimeError(f"Startup job recovery failed: {failed}") from None

    async with mcp.session_manager.run():
        yield


app = FastAPI(title=settings.app_name, version="0.2.0", lifespan=lifespan)
app.middleware("http")(observability_middleware)
app.middleware("http")(rate_limit_middleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[x.strip() for x in settings.cors_origins.split(",") if x.strip()],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
# Keep security headers outside CORS so preflight responses receive them too.
app.add_middleware(BaseHTTPMiddleware, dispatch=security_headers_middleware)
app.include_router(router, prefix="/api/v1")
app.include_router(advanced_router, prefix="/api/v1")
app.include_router(feedback_analytics_router, prefix="/api/v1")
app.mount("/mcp", mcp_http_app)


@app.get("/metrics", include_in_schema=False)
def metrics():
    return metrics_response()


@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.get("/health/ready")
def ready():
    checks = {}
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            if settings.environment.lower() == "production":
                assert_database_schema_current(conn)
        checks["database"] = "ok"
        if settings.environment.lower() == "production":
            checks["schema"] = "ok"
    except Exception:
        checks["database"] = "error"
        if settings.environment.lower() == "production":
            checks["schema"] = "error"
    try:
        redis_connection().ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "error"
    try:
        from app.services.vector_store import client
        client().get_collections()
        checks["qdrant"] = "ok"
    except Exception:
        checks["qdrant"] = "error"
    try:
        from neo4j import GraphDatabase
        driver = GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_username, settings.neo4j_password),
        )
        driver.verify_connectivity()
        driver.close()
        checks["neo4j"] = "ok"
    except Exception:
        checks["neo4j"] = "error"

    recovery_errors = getattr(app.state, "startup_recovery_errors", [])
    checks["startup_recovery"] = "error" if recovery_errors else "ok"
    if not all(value == "ok" for value in checks.values()):
        raise HTTPException(503, {"status": "not_ready", "dependencies": checks})
    return {"status": "ready", "dependencies": checks}
