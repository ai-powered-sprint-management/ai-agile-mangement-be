"""allocate project team members to sprints

Revision ID: 0006_sprint_resources
Revises: 0005_story_assignees
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006_sprint_resources"
down_revision = "0005_story_assignees"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sprint_team_members",
        sa.Column(
            "sprint_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sprints.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "member_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("team_members.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )


def downgrade() -> None:
    op.drop_table("sprint_team_members")
