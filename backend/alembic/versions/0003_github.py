"""github repositories, commits and deployments

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "repositories",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid,
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("full_name", sa.String(201), nullable=False),
        sa.Column("html_url", sa.String(300), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("default_branch", sa.String(250), nullable=False),
        sa.Column("language", sa.String(100)),
        sa.Column("is_private", sa.Boolean, nullable=False),
        sa.Column("stars", sa.Integer, nullable=False, server_default="0"),
        sa.Column("open_issues", sa.Integer, nullable=False, server_default="0"),
        sa.Column("token_encrypted", sa.Text),
        sa.Column("webhook_secret_encrypted", sa.Text, nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "commits",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "repository_id",
            sa.Uuid,
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sha", sa.String(64), nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("author_name", sa.String(200), nullable=False),
        sa.Column("author_login", sa.String(100)),
        sa.Column("branch", sa.String(250)),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("url", sa.String(500)),
        sa.UniqueConstraint("repository_id", "sha", name="uq_commits_repo_sha"),
    )
    op.create_index("ix_commits_repository_id", "commits", ["repository_id"])
    op.create_table(
        "github_deployments",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "repository_id",
            sa.Uuid,
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("github_id", sa.BigInteger, nullable=False),
        sa.Column("environment", sa.String(100), nullable=False),
        sa.Column("ref", sa.String(250), nullable=False),
        sa.Column("sha", sa.String(64), nullable=False),
        sa.Column("state", sa.String(30), nullable=False),
        sa.Column("creator", sa.String(100)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("repository_id", "github_id", name="uq_ghdep_repo_id"),
    )
    op.create_index("ix_github_deployments_repository_id", "github_deployments", ["repository_id"])


def downgrade() -> None:
    op.drop_table("github_deployments")
    op.drop_table("commits")
    op.drop_table("repositories")
