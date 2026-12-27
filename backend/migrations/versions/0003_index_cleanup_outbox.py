"""Add a durable outbox for external index artifact cleanup."""
from alembic import op
import sqlalchemy as sa

revision = "0003_index_cleanup_outbox"
down_revision = "0002_durable_index_generations"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if "index_cleanup_tasks" not in sa.inspect(bind).get_table_names():
        op.create_table(
            "index_cleanup_tasks",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("document_id", sa.String(length=36), nullable=False),
            sa.Column("workspace_id", sa.String(length=36), nullable=False),
            sa.Column("resource_type", sa.String(length=20), nullable=False),
            sa.Column("chunk_ids_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        )
    indexes = {item["name"] for item in sa.inspect(bind).get_indexes("index_cleanup_tasks")}
    for name, column in (
        ("ix_index_cleanup_tasks_document_id", "document_id"),
        ("ix_index_cleanup_tasks_workspace_id", "workspace_id"),
        ("ix_index_cleanup_tasks_resource_type", "resource_type"),
        ("ix_index_cleanup_tasks_status", "status"),
        ("ix_index_cleanup_tasks_next_attempt_at", "next_attempt_at"),
    ):
        if name not in indexes:
            op.create_index(name, "index_cleanup_tasks", [column], unique=False)


def downgrade():
    bind = op.get_bind()
    if "index_cleanup_tasks" not in sa.inspect(bind).get_table_names():
        return
    indexes = {item["name"] for item in sa.inspect(bind).get_indexes("index_cleanup_tasks")}
    for name in (
        "ix_index_cleanup_tasks_next_attempt_at",
        "ix_index_cleanup_tasks_status",
        "ix_index_cleanup_tasks_resource_type",
        "ix_index_cleanup_tasks_workspace_id",
        "ix_index_cleanup_tasks_document_id",
    ):
        if name in indexes:
            op.drop_index(name, table_name="index_cleanup_tasks")
    op.drop_table("index_cleanup_tasks")
