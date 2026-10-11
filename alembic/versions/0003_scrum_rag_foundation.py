"""add Scrum artifacts and RAG-ready story metadata

Revision ID: 0003_scrum_rag_foundation
Revises: 0002_add_users
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_scrum_rag_foundation"
down_revision = "0002_add_users"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sprints", sa.Column("goal", sa.String(240), nullable=False, server_default="Deliver the highest-value usable increment"))
    op.add_column("sprints", sa.Column("review_notes", sa.Text(), nullable=True))
    op.add_column("sprints", sa.Column("retrospective_notes", sa.Text(), nullable=True))
    op.add_column("stories", sa.Column("acceptance_criteria", sa.Text(), nullable=False, server_default=""))
    op.add_column("stories", sa.Column("done", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "impediments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("sprint_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sprints.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("resolved", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "knowledge_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_type", sa.String(50), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("source_uri", sa.String(500), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("project_id", "content_hash", name="uq_knowledge_document_hash"),
    )
    op.create_table(
        "knowledge_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", sa.JSON(), nullable=True),
        sa.UniqueConstraint("document_id", "chunk_index", name="uq_knowledge_chunk_order"),
    )


def downgrade() -> None:
    op.drop_table("knowledge_chunks")
    op.drop_table("knowledge_documents")
    op.drop_table("impediments")
    op.drop_column("stories", "done")
    op.drop_column("stories", "acceptance_criteria")
    op.drop_column("sprints", "retrospective_notes")
    op.drop_column("sprints", "review_notes")
    op.drop_column("sprints", "goal")