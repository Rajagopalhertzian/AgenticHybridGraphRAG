"""Create baseline tables and add document lifecycle metadata."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
revision="0001_initial_schema"
down_revision=None
branch_labels=None
depends_on=None

def upgrade():
    # Existing installations retain their data; create missing tables first.
    from app.core.database import Base
    from app.models import entities
    bind=op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)
    inspector=inspect(bind)
    if "documents" in inspector.get_table_names():
        existing={c["name"] for c in inspector.get_columns("documents")}
        additions=[
          ("access_mode",sa.String(20), "'workspace'"),
          ("ingestion_job_id",sa.String(100), "NULL"),
          ("progress",sa.Integer(), "0"),
          ("stage",sa.String(40), "'queued'"),
          ("file_size",sa.Integer(), "0"),
          ("page_count",sa.Integer(), "0"),
          ("chunk_count",sa.Integer(), "0"),
          ("token_count",sa.Integer(), "0"),
          ("entity_count",sa.Integer(), "0"),
          ("relation_count",sa.Integer(), "0"),
          ("duration_ms",sa.Integer(), "0"),
          ("updated_at",sa.DateTime(timezone=True), "CURRENT_TIMESTAMP"),
        ]
        for name,typ,default in additions:
            if name not in existing:
                op.add_column("documents",sa.Column(name,typ,nullable=(name=="ingestion_job_id"),server_default=None if name=="ingestion_job_id" else sa.text(default)))
def downgrade():
    pass
