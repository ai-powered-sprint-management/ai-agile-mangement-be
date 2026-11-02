"""link stories to assigned project team members

Revision ID: 0005_story_assignees
Revises: 0004_embedding_model
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005_story_assignees"
down_revision = "0004_embedding_model"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "stories",
        sa.Column("assigned_member_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_stories_assigned_member_id_team_members",
        "stories",
        "team_members",
        ["assigned_member_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_stories_assigned_member_id_team_members",
        "stories",
        type_="foreignkey",
    )
    op.drop_column("stories", "assigned_member_id")
