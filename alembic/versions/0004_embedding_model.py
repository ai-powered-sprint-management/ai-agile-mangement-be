"""track the embedding model used by each RAG chunk

Revision ID: 0004_embedding_model
Revises: 0003_scrum_rag_foundation
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_embedding_model"
down_revision = "0003_scrum_rag_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "knowledge_chunks",
        sa.Column("embedding_model", sa.String(length=100), nullable=False, server_default="local-hash-128"),
    )


def downgrade() -> None:
    op.drop_column("knowledge_chunks", "embedding_model")
