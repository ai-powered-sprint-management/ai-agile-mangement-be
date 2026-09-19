"""create initial agile schema

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-09-13
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "pgcrypto"')
    priority = postgresql.ENUM("high", "medium", "low", name="story_priority", create_type=False)
    status = postgresql.ENUM("todo", "progress", "review", "done", name="story_status", create_type=False)
    member_status = postgresql.ENUM("available", "sprint", name="member_status", create_type=False)
    priority.create(op.get_bind(), checkfirst=True)
    status.create(op.get_bind(), checkfirst=True)
    member_status.create(op.get_bind(), checkfirst=True)
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table("projects", sa.Column("id", uuid, primary_key=True), sa.Column("code", sa.String(20), nullable=False, unique=True), sa.Column("name", sa.String(120), nullable=False), sa.Column("description", sa.Text(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()))
    op.create_table("sprints", sa.Column("id", uuid, primary_key=True), sa.Column("project_id", uuid, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False), sa.Column("name", sa.String(80), nullable=False), sa.Column("start_date", sa.Date(), nullable=False), sa.Column("end_date", sa.Date(), nullable=False), sa.Column("capacity_points", sa.Integer(), nullable=False, server_default="0"))
    op.create_table("teams", sa.Column("id", uuid, primary_key=True), sa.Column("project_id", uuid, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False), sa.Column("name", sa.String(100), nullable=False), sa.Column("short_name", sa.String(50), nullable=False))
    op.create_table("team_members", sa.Column("id", uuid, primary_key=True), sa.Column("team_id", uuid, sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False), sa.Column("name", sa.String(120), nullable=False), sa.Column("role", sa.String(120), nullable=False), sa.Column("initials", sa.String(5), nullable=False), sa.Column("status", member_status, nullable=False, server_default="available"))
    op.create_table("stories", sa.Column("id", uuid, primary_key=True), sa.Column("project_id", uuid, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False), sa.Column("sprint_id", uuid, sa.ForeignKey("sprints.id", ondelete="SET NULL")), sa.Column("key", sa.String(30), nullable=False), sa.Column("title", sa.String(240), nullable=False), sa.Column("story_type", sa.String(50), nullable=False, server_default="Feature"), sa.Column("priority", priority, nullable=False, server_default="medium"), sa.Column("points", sa.Integer(), nullable=False, server_default="3"), sa.Column("status", status, nullable=False, server_default="todo"), sa.Column("owner_initials", sa.String(5), nullable=False), sa.Column("ai_signal", sa.String(80), nullable=False, server_default="Needs review"), sa.UniqueConstraint("project_id", "key", name="uq_stories_project_key"))


def downgrade() -> None:
    op.drop_table("stories")
    op.drop_table("team_members")
    op.drop_table("teams")
    op.drop_table("sprints")
    op.drop_table("projects")
    op.execute("DROP TYPE IF EXISTS member_status")
    op.execute("DROP TYPE IF EXISTS story_status")
    op.execute("DROP TYPE IF EXISTS story_priority")
