"""security scans

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scan_runs",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("project_id", sa.Uuid, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("ref", sa.String(250)),
        sa.Column("commit_sha", sa.String(64)),
        sa.Column("build_id", sa.Uuid, sa.ForeignKey("builds.id", ondelete="SET NULL")),
        sa.Column("requested_by", sa.Uuid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("summary", sa.String(200)),
        sa.Column("counts", postgresql.JSONB),
        sa.Column("findings", postgresql.JSONB),
        sa.Column("error", sa.String(500)),
        sa.Column("log", sa.Text, nullable=False, server_default=""),
        sa.Column("queued_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('secrets', 'dependencies', 'image')", name="ck_scan_runs_kind"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_scan_runs_status"
        ),
    )
    op.create_index(
        "uq_scan_runs_one_active", "scan_runs", ["project_id", "kind"], unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index("ix_scan_runs_project_queued", "scan_runs", ["project_id", "queued_at"])


def downgrade() -> None:
    op.drop_table("scan_runs")
