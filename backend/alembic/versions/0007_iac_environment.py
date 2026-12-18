"""cloud emulator environment on IaC targets

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "iac_targets",
        sa.Column("environment", sa.String(20), nullable=False, server_default="none"),
    )


def downgrade() -> None:
    op.drop_column("iac_targets", "environment")
