"""Initial ScholarScout platform schema (users, search_jobs, saved_leads).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-16
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "search_jobs",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("mode", sa.String(length=32), nullable=False, server_default="academic"),
        sa.Column("summary", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("query_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("progress_message", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("total_found", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("with_email_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("results_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("error_message", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_search_jobs_user_id", "search_jobs", ["user_id"])
    op.create_index("ix_search_jobs_mode", "search_jobs", ["mode"])
    op.create_index("ix_search_jobs_status", "search_jobs", ["status"])

    op.create_table(
        "saved_leads",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("mode", sa.String(length=32), nullable=False, server_default="business"),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("designation", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("organization", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("category", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("email", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("email_status", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("profile_url", sa.String(length=1000), nullable=False, server_default=""),
        sa.Column("website", sa.String(length=1000), nullable=False, server_default=""),
        sa.Column("location", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("source_url", sa.String(length=1000), nullable=False, server_default=""),
        sa.Column("confidence", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("confidence_score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("raw_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_saved_leads_user_id", "saved_leads", ["user_id"])
    op.create_index("ix_saved_leads_mode", "saved_leads", ["mode"])
    op.create_index("ix_saved_leads_email", "saved_leads", ["email"])


def downgrade() -> None:
    op.drop_table("saved_leads")
    op.drop_table("search_jobs")
    op.drop_table("users")
