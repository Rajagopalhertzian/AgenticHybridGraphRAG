from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from app.core.config import settings

# Bump this when a new Alembic migration becomes the production schema head.
EXPECTED_SCHEMA_REVISION = "0004_message_source_acl"

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, pool_pre_ping=True, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def assert_database_schema_current(connection):
    """Fail closed unless Alembic has applied the repository's expected head."""
    try:
        revision = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one_or_none()
    except Exception:
        raise RuntimeError("Database Alembic revision is missing or unreadable") from None
    if revision != EXPECTED_SCHEMA_REVISION:
        raise RuntimeError("Database schema is not at the expected Alembic revision")
    return revision


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
