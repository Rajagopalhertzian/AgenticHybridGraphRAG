"""Introduce durable document index generations and backfill active indexes."""
from datetime import datetime, timezone
from uuid import uuid4

from alembic import op
import sqlalchemy as sa

revision = "0002_durable_index_generations"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def _ensure_index(bind, table_name, index_name, columns):
    indexes = {item["name"] for item in sa.inspect(bind).get_indexes(table_name)}
    if index_name not in indexes:
        op.create_index(index_name, table_name, columns, unique=False)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table_names = set(inspector.get_table_names())

    # The baseline migration uses current ORM metadata to create missing tables.
    # Guard each DDL operation so fresh installs and upgrades from older schemas
    # both work regardless of whether create_all already materialized new fields.
    if "active_generation_id" not in {
        column["name"] for column in inspector.get_columns("documents")
    }:
        op.add_column(
            "documents",
            sa.Column("active_generation_id", sa.String(length=36), nullable=True),
        )
    if "generation_id" not in {
        column["name"] for column in inspector.get_columns("chunks")
    }:
        op.add_column(
            "chunks",
            sa.Column("generation_id", sa.String(length=36), nullable=True),
        )

    if "index_generations" not in table_names:
        op.create_table(
            "index_generations",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "document_id",
                sa.String(length=36),
                sa.ForeignKey("documents.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("workspace_id", sa.String(length=36), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="staging"),
            sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        )

    _ensure_index(bind, "documents", "ix_documents_active_generation_id", ["active_generation_id"])
    _ensure_index(bind, "chunks", "ix_chunks_generation_id", ["generation_id"])
    _ensure_index(bind, "index_generations", "ix_index_generations_document_id", ["document_id"])
    _ensure_index(bind, "index_generations", "ix_index_generations_workspace_id", ["workspace_id"])
    _ensure_index(bind, "index_generations", "ix_index_generations_status", ["status"])

    # Preserve existing indexed content as generation 1 without re-embedding it.
    documents = bind.execute(
        sa.text(
            "SELECT id, workspace_id FROM documents "
            "WHERE status = 'indexed' AND active_generation_id IS NULL"
        )
    ).mappings()
    for document in documents:
        chunk_ids = [
            row[0]
            for row in bind.execute(
                sa.text(
                    "SELECT id FROM chunks "
                    "WHERE document_id = :document_id AND generation_id IS NULL"
                ),
                {"document_id": document["id"]},
            )
        ]
        if not chunk_ids:
            continue
        generation_id = str(uuid4())
        now = datetime.now(timezone.utc)
        bind.execute(
            sa.text(
                "INSERT INTO index_generations "
                "(id, document_id, workspace_id, status, chunk_count, created_at, activated_at) "
                "VALUES (:id, :document_id, :workspace_id, 'active', :chunk_count, :created_at, :activated_at)"
            ),
            {
                "id": generation_id,
                "document_id": document["id"],
                "workspace_id": document["workspace_id"],
                "chunk_count": len(chunk_ids),
                "created_at": now,
                "activated_at": now,
            },
        )
        bind.execute(
            sa.text(
                "UPDATE chunks SET generation_id = :generation_id "
                "WHERE document_id = :document_id AND generation_id IS NULL"
            ),
            {"generation_id": generation_id, "document_id": document["id"]},
        )
        bind.execute(
            sa.text(
                "UPDATE documents SET active_generation_id = :generation_id "
                "WHERE id = :document_id AND active_generation_id IS NULL"
            ),
            {"generation_id": generation_id, "document_id": document["id"]},
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "index_generations" in inspector.get_table_names():
        indexes = {item["name"] for item in inspector.get_indexes("index_generations")}
        for name in (
            "ix_index_generations_status",
            "ix_index_generations_workspace_id",
            "ix_index_generations_document_id",
        ):
            if name in indexes:
                op.drop_index(name, table_name="index_generations")
        op.drop_table("index_generations")

    for table_name, column_name, index_name in (
        ("chunks", "generation_id", "ix_chunks_generation_id"),
        ("documents", "active_generation_id", "ix_documents_active_generation_id"),
    ):
        columns = {column["name"] for column in sa.inspect(bind).get_columns(table_name)}
        if column_name in columns:
            indexes = {item["name"] for item in sa.inspect(bind).get_indexes(table_name)}
            if index_name in indexes:
                op.drop_index(index_name, table_name=table_name)
            op.drop_column(table_name, column_name)
