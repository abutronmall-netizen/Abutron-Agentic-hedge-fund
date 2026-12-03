"""paper-only autonomous trading policies and decision runs

Revision ID: d4a8c2f61e90
Revises: b7f3c91d2a44
Create Date: 2026-12-03 11:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4a8c2f61e90"
down_revision: Union[str, None] = "b7f3c91d2a44"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "paper_automation_policies",
        sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("strategy", sa.String(30), nullable=False),
        sa.Column("symbols", sa.JSON(), nullable=False),
        sa.Column("max_order_notional", sa.Float(), nullable=False),
        sa.Column("max_trades_per_day", sa.Integer(), nullable=False),
        sa.Column("interval_seconds", sa.Integer(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(120), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("workspace"),
    )
    op.create_index("ix_paper_automation_policies_next_run_at", "paper_automation_policies", ["next_run_at"], unique=False)
    op.create_table(
        "paper_automation_runs",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(20), nullable=False),
        sa.Column("strategy", sa.String(30), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("decisions", sa.JSON(), nullable=False),
        sa.Column("order_ids", sa.JSON(), nullable=False),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("external_order_sent", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_paper_automation_runs_workspace", "paper_automation_runs", ["workspace"], unique=False)
    op.create_index("ix_paper_automation_runs_status", "paper_automation_runs", ["status"], unique=False)
    op.create_index("ix_paper_automation_runs_created_at", "paper_automation_runs", ["created_at"], unique=False)
    op.add_column("paper_orders", sa.Column("automation_run_id", sa.String(40), nullable=True))
    op.create_index("ix_paper_orders_automation_run_id", "paper_orders", ["automation_run_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_paper_orders_automation_run_id", table_name="paper_orders")
    op.drop_column("paper_orders", "automation_run_id")
    op.drop_index("ix_paper_automation_runs_created_at", table_name="paper_automation_runs")
    op.drop_index("ix_paper_automation_runs_status", table_name="paper_automation_runs")
    op.drop_index("ix_paper_automation_runs_workspace", table_name="paper_automation_runs")
    op.drop_table("paper_automation_runs")
    op.drop_index("ix_paper_automation_policies_next_run_at", table_name="paper_automation_policies")
    op.drop_table("paper_automation_policies")
