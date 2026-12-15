"""pipeline settings, builds and deployments

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _project_fk() -> sa.Column:
    return sa.Column(
        "project_id", sa.Uuid, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )


def _user_fk() -> sa.Column:
    return sa.Column("triggered_by", sa.Uuid, sa.ForeignKey("users.id", ondelete="SET NULL"))


def upgrade() -> None:
    op.create_table(
        "pipeline_settings",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid,
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("image_repo", sa.String(200), nullable=False),
        sa.Column("dockerfile", sa.String(200), nullable=False, server_default="Dockerfile"),
        sa.Column("context_dir", sa.String(200), nullable=False, server_default="."),
        sa.Column("test_command", sa.String(500)),
        sa.Column("auto_build_branch", sa.String(250)),
        sa.Column("container_port", sa.Integer),
        sa.Column("host_port", sa.Integer),
        sa.Column("registry_username", sa.String(100)),
        sa.Column("registry_token_encrypted", sa.Text),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    # Two projects cannot claim the same port on this computer.
    op.create_index(
        "uq_pipeline_host_port",
        "pipeline_settings",
        ["host_port"],
        unique=True,
        postgresql_where=sa.text("host_port IS NOT NULL"),
    )

    op.create_table(
        "builds",
        sa.Column("id", sa.Uuid, primary_key=True),
        _project_fk(),
        sa.Column("ref", sa.String(250), nullable=False),
        sa.Column("commit_sha", sa.String(64)),
        sa.Column("trigger", sa.String(20), nullable=False),
        _user_fk(),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(20)),
        sa.Column("tests_ran", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("pushed", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("image_tag", sa.String(300)),
        sa.Column("image_digest", sa.String(300)),
        sa.Column("error", sa.String(500)),
        sa.Column("log", sa.Text, nullable=False, server_default=""),
        sa.Column("cancel_requested", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')", name="ck_builds_status"
        ),
    )
    op.create_index(
        "uq_builds_one_active",
        "builds",
        ["project_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index("ix_builds_project_queued", "builds", ["project_id", "queued_at"])

    op.create_table(
        "deployments",
        sa.Column("id", sa.Uuid, primary_key=True),
        _project_fk(),
        sa.Column("build_id", sa.Uuid, sa.ForeignKey("builds.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        _user_fk(),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("superseded_at", sa.DateTime(timezone=True)),
        sa.Column("error", sa.String(500)),
        sa.Column("log", sa.Text, nullable=False, server_default=""),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_deployments_status"
        ),
        sa.CheckConstraint("kind IN ('deploy', 'rollback')", name="ck_deployments_kind"),
    )
    op.create_index(
        "uq_deployments_one_active",
        "deployments",
        ["project_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index("ix_deployments_project_queued", "deployments", ["project_id", "queued_at"])


def downgrade() -> None:
    op.drop_table("deployments")
    op.drop_table("builds")
    op.drop_table("pipeline_settings")
