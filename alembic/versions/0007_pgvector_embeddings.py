"""store RAG embeddings in pgvector

Revision ID: 0007_pgvector_embeddings
Revises: 0006_sprint_resources
"""
from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector


revision = "0007_pgvector_embeddings"
down_revision = "0006_sprint_resources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM knowledge_chunks
                WHERE embedding IS NOT NULL
                  AND CASE
                      WHEN jsonb_typeof(embedding::jsonb) = 'array'
                      THEN jsonb_array_length(embedding::jsonb) <> 1536
                      ELSE TRUE
                  END
            ) THEN
                RAISE EXCEPTION
                    'Cannot migrate knowledge_chunks: embeddings must be arrays of exactly 1536 values';
            END IF;
        END
        $$
        """
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("embedding_vector", Vector(1536), nullable=True),
    )
    op.execute(
        """
        UPDATE knowledge_chunks
        SET embedding_vector = embedding::text::vector
        WHERE embedding IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_knowledge_chunks_embedding_cosine
        ON knowledge_chunks
        USING hnsw (embedding_vector vector_cosine_ops)
        """
    )
    op.drop_column("knowledge_chunks", "embedding")
    op.alter_column(
        "knowledge_chunks",
        "embedding_vector",
        new_column_name="embedding",
    )


def downgrade() -> None:
    op.add_column(
        "knowledge_chunks",
        sa.Column("embedding_json", sa.JSON(), nullable=True),
    )
    op.execute(
        """
        UPDATE knowledge_chunks
        SET embedding_json = embedding::text::json
        WHERE embedding IS NOT NULL
        """
    )
    op.drop_index(
        "ix_knowledge_chunks_embedding_cosine",
        table_name="knowledge_chunks",
    )
    op.drop_column("knowledge_chunks", "embedding")
    op.alter_column(
        "knowledge_chunks",
        "embedding_json",
        new_column_name="embedding",
    )
