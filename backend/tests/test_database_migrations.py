import pytest
from sqlalchemy import create_engine, text

from app.core.database import assert_database_schema_current, EXPECTED_SCHEMA_REVISION


def test_database_schema_check_accepts_current_alembic_revision():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        connection.execute(
            text("INSERT INTO alembic_version (version_num) VALUES (:revision)"),
            {"revision": EXPECTED_SCHEMA_REVISION},
        )
        assert assert_database_schema_current(connection) == EXPECTED_SCHEMA_REVISION
    engine.dispose()


def test_database_schema_check_rejects_outdated_revision():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        connection.execute(
            text("INSERT INTO alembic_version (version_num) VALUES ('0003_index_cleanup_outbox')")
        )
        with pytest.raises(RuntimeError, match="expected Alembic revision"):
            assert_database_schema_current(connection)
    engine.dispose()


def test_database_schema_check_rejects_missing_alembic_table():
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        with pytest.raises(RuntimeError, match="revision is missing or unreadable"):
            assert_database_schema_current(connection)
    engine.dispose()
