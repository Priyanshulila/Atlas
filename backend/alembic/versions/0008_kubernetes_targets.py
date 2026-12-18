"""allow Kubernetes as an IaC target tool

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_iac_targets_tool", "iac_targets", type_="check")
    op.create_check_constraint(
        "ck_iac_targets_tool", "iac_targets", "tool IN ('terraform', 'ansible', 'kubernetes')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM iac_targets WHERE tool = 'kubernetes'")
    op.drop_constraint("ck_iac_targets_tool", "iac_targets", type_="check")
    op.create_check_constraint("ck_iac_targets_tool", "iac_targets", "tool IN ('terraform', 'ansible')")
