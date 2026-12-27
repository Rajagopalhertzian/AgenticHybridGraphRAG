import pytest


def test_health_import():
    from app.main import live
    assert live() == {"status": "alive"}


def test_readiness_does_not_expose_dependency_exception_details(monkeypatch):
    from fastapi import HTTPException
    from app import main
    from app.core import database
    from app.services import vector_store
    from neo4j import GraphDatabase

    class BrokenConnection:
        def __enter__(self):
            raise RuntimeError("postgres://user:secret@db/private")

        def __exit__(self, *args):
            return False

    class BrokenDriver:
        def verify_connectivity(self):
            raise RuntimeError("neo4j-password=secret")

        def close(self):
            pass

    monkeypatch.setattr(database.engine, "connect", lambda: BrokenConnection())
    monkeypatch.setattr(main, "redis_connection", lambda: type(
        "BrokenRedis", (), {"ping": lambda self: (_ for _ in ()).throw(
            RuntimeError("redis://:secret@cache/0")
        )})())
    monkeypatch.setattr(vector_store, "client", lambda: type(
        "BrokenQdrant", (), {"get_collections": lambda self: (_ for _ in ()).throw(
            RuntimeError("qdrant-api-key=secret")
        )})())
    monkeypatch.setattr(GraphDatabase, "driver", lambda *args, **kwargs: BrokenDriver())

    with pytest.raises(HTTPException) as exc:
        main.ready()

    assert exc.value.status_code == 503
    detail = str(exc.value.detail)
    assert "not_ready" in detail
    assert "error" in detail
    for secret in ("secret", "postgres://", "redis://", "qdrant-api-key"):
        assert secret not in detail


def test_production_readiness_reports_schema_migration_failure(monkeypatch):
    from fastapi import HTTPException
    from app import main
    from app.core.config import settings
    from app.core import database

    class Connection:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def execute(self, statement):
            return type("Result", (), {"scalar_one_or_none": lambda self: "0003_index_cleanup_outbox"})()

    class Engine:
        def connect(self):
            return Connection()

    class Redis:
        def ping(self):
            pass

    class Qdrant:
        def get_collections(self):
            pass

    class Neo4jDriver:
        def verify_connectivity(self):
            pass
        def close(self):
            pass

    from app.services import vector_store
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(database, "engine", Engine())
    monkeypatch.setattr(main, "engine", database.engine)
    monkeypatch.setattr(main, "redis_connection", lambda: Redis())
    monkeypatch.setattr(vector_store, "client", lambda: Qdrant())
    from neo4j import GraphDatabase
    monkeypatch.setattr(GraphDatabase, "driver", lambda *args, **kwargs: Neo4jDriver())

    with pytest.raises(HTTPException) as exc:
        main.ready()
    assert exc.value.status_code == 503
    assert exc.value.detail["dependencies"]["schema"] == "error"


def test_production_readiness_fails_when_startup_recovery_is_incomplete(monkeypatch):
    from fastapi import HTTPException
    from app import main
    from app.core.config import settings
    from app.core import database
    from app.services import vector_store
    from neo4j import GraphDatabase

    class Connection:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def execute(self, statement):
            return type("Result", (), {"scalar_one_or_none": lambda self: "0004_message_source_acl"})()

    class Engine:
        def connect(self):
            return Connection()

    class Redis:
        def ping(self):
            pass

    class Qdrant:
        def get_collections(self):
            pass

    class Neo4jDriver:
        def verify_connectivity(self):
            pass
        def close(self):
            pass

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(database, "engine", Engine())
    monkeypatch.setattr(main, "engine", database.engine)
    monkeypatch.setattr(main, "redis_connection", lambda: Redis())
    monkeypatch.setattr(vector_store, "client", lambda: Qdrant())
    monkeypatch.setattr(GraphDatabase, "driver", lambda *args, **kwargs: Neo4jDriver())
    monkeypatch.setattr(main.app.state, "startup_recovery_errors", ["ingestion"], raising=False)

    with pytest.raises(HTTPException) as exc:
        main.ready()
    assert exc.value.status_code == 503
    assert exc.value.detail["dependencies"]["startup_recovery"] == "error"
