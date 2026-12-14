import pytest
def test_health_import():
    from app.main import live
    assert live() == {"status": "alive"}


def test_readiness_does_not_expose_dependency_exception_details(monkeypatch):
    from fastapi import HTTPException
    from app import main
    from app.core import database
    from app.services import jobs, vector_store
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
    monkeypatch.setattr(jobs, "redis_connection", lambda: type(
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
