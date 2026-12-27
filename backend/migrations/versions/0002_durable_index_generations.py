"""Introduce durable document index generations and backfill active indexes."""
from datetime import datetime, timezone
from uuid import uuid4

from alembic import op
import sqlalchemy as sa

revision = "0002_durable_index_generations"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "documents",
        sa.Column("active_generation_id", sa.String(length=36), nullable=True),
    )
    op.create_index(
        "ix_documents_active_generation_id",
        "documents",
        ["active_generation_id"],
        unique=False,
    )
    op.add_column(
        "chunks",
        sa.Column("generation_id", sa.String(length=36), nullable=True),
    )
    op.create_index("ix_chunks_generation_id", "chunks", ["generation_id"], unique=False)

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
    op.create_index("ix_index_generations_document_id", "index_generations", ["document_id"])
    op.create_index("ix_index_generations_workspace_id", "index_generations", ["workspace_id"])
    op.create_index("ix_index_generations_status", "index_generations", ["status"])

    # Preserve existing indexed content as generation 1 without re-embedding it.
    bind = op.get_bind()
    documents = bind.execute(
        sa.text("SELECT id, workspace_id FROM documents WHERE status = 'indexed'")
    ).mappings()
    for document in documents:
        chunk_ids = [
            row[0]
            for row in bind.execute(
                sa.text("SELECT id FROM chunks WHERE document_id = :document_id"),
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
            sa.text("UPDATE chunks SET generation_id = :generation_id WHERE document_id = :document_id"),
            {"generation_id": generation_id, "document_id": document["id"]},
        )
        bind.execute(
            sa.text("UPDATE documents SET active_generation_id = :generation_id WHERE id = :document_id"),
            {"generation_id": generation_id, "document_id": document["id"]},
        )


def downgrade():
    op.drop_index("ix_index_generations_status", table_name="index_generations")
    op.drop_index("ix_index_generations_workspace_id", table_name="index_generations")
    op.drop_index("ix_index_generations_document_id", table_name="index_generations")
    op.drop_table("index_generations")
    op.drop_index("ix_chunks_generation_id", table_name="chunks")
    op.drop_column("chunks", "generation_id")
    op.drop_index("ix_documents_active_generation_id", table_name="documents")
    op.drop_column("documents", "active_generation_id")
