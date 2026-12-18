"""infrastructure as code: targets, state, runs

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "iac_targets",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("project_id", sa.Uuid, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("tool", sa.String(20), nullable=False),
        sa.Column("directory", sa.String(200), nullable=False, server_default="."),
        sa.Column("playbook", sa.String(200)),
        sa.Column("inventory", sa.String(200)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("tool IN ('terraform', 'ansible')", name="ck_iac_targets_tool"),
        sa.UniqueConstraint("project_id", "name", name="uq_iac_targets_name"),
    )
    op.create_table(
        "iac_states",
        sa.Column(
            "target_id", sa.Uuid, sa.ForeignKey("iac_targets.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("data_encrypted", sa.Text, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "iac_runs",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("project_id", sa.Uuid, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_id", sa.Uuid, sa.ForeignKey("iac_targets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action", sa.String(10), nullable=False),
        sa.Column("destroy", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("ref", sa.String(250), nullable=False),
        sa.Column("commit_sha", sa.String(64)),
        sa.Column("plan_run_id", sa.Uuid, sa.ForeignKey("iac_runs.id", ondelete="SET NULL")),
        sa.Column("requested_by", sa.Uuid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("has_changes", sa.Boolean),
        sa.Column("summary", sa.String(200)),
        sa.Column("plan_digest", sa.String(64)),
        sa.Column("plan_encrypted", sa.Text),
        sa.Column("error", sa.String(500)),
        sa.Column("log", sa.Text, nullable=False, server_default=""),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("action IN ('plan', 'apply')", name="ck_iac_runs_action"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_iac_runs_status"
        ),
    )
    op.create_index(
        "uq_iac_runs_one_active",
        "iac_runs",
        ["target_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index("ix_iac_runs_project_queued", "iac_runs", ["project_id", "queued_at"])


def downgrade() -> None:
    op.drop_table("iac_runs")
    op.drop_table("iac_states")
    op.drop_table("iac_targets")
