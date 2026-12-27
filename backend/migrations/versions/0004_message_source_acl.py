"""Track source documents for persisted assistant conversation messages."""
from alembic import op
import sqlalchemy as sa

revision = "0004_message_source_acl"
down_revision = "0003_index_cleanup_outbox"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("messages")}
    if "source_document_ids_json" not in columns:
        op.add_column(
            "messages",
            sa.Column("source_document_ids_json", sa.Text(), nullable=True),
        )


def downgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("messages")}
    if "source_document_ids_json" in columns:
        op.drop_column("messages", "source_document_ids_json")
