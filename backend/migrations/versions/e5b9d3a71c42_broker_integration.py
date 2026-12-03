"""MT5 and cTrader accounts and guarded external order intents

Revision ID: e5b9d3a71c42
Revises: d4a8c2f61e90
Create Date: 2026-12-03 12:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e5b9d3a71c42"
down_revision: Union[str, None] = "d4a8c2f61e90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "broker_accounts",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("alias", sa.String(120), nullable=False),
        sa.Column("broker", sa.String(40), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("environment", sa.String(10), nullable=False),
        sa.Column("server", sa.String(160), nullable=False),
        sa.Column("credential_secret_ref", sa.String(120), nullable=False),
        sa.Column("symbol_map", sa.JSON(), nullable=False),
        sa.Column("max_order_volume_lots", sa.Float(), nullable=False),
        sa.Column("max_order_notional", sa.Float(), nullable=False),
        sa.Column("max_daily_orders", sa.Integer(), nullable=False),
        sa.Column("routing_enabled", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_snapshot", sa.JSON(), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("updated_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace", "alias", name="uq_broker_accounts_workspace_alias"),
    )
    op.create_index("ix_broker_accounts_workspace", "broker_accounts", ["workspace"], unique=False)
    op.create_index("ix_broker_accounts_status", "broker_accounts", ["status"], unique=False)
    op.create_table(
        "broker_orders",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("account_id", sa.String(40), nullable=False),
        sa.Column("account_version", sa.Integer(), nullable=False),
        sa.Column("client_order_id", sa.String(40), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("volume_lots", sa.Float(), nullable=False),
        sa.Column("environment", sa.String(10), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("reference_price", sa.Float(), nullable=True),
        sa.Column("estimated_notional", sa.Float(), nullable=True),
        sa.Column("notional_currency", sa.String(16), nullable=False),
        sa.Column("risk_snapshot", sa.JSON(), nullable=False),
        sa.Column("broker_order_id", sa.String(80), nullable=True),
        sa.Column("broker_deal_id", sa.String(80), nullable=True),
        sa.Column("execution_price", sa.Float(), nullable=True),
        sa.Column("executed_volume_lots", sa.Float(), nullable=True),
        sa.Column("result_metadata", sa.JSON(), nullable=False),
        sa.Column("submission_attempted", sa.Boolean(), nullable=False),
        sa.Column("external_order_sent", sa.Boolean(), nullable=True),
        sa.Column("live_order_sent", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["account_id"], ["broker_accounts.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace", "client_order_id", name="uq_broker_orders_workspace_client_id"),
    )
    op.create_index("ix_broker_orders_workspace", "broker_orders", ["workspace"], unique=False)
    op.create_index("ix_broker_orders_account_id", "broker_orders", ["account_id"], unique=False)
    op.create_index("ix_broker_orders_symbol", "broker_orders", ["symbol"], unique=False)
    op.create_index("ix_broker_orders_status", "broker_orders", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_broker_orders_status", table_name="broker_orders")
    op.drop_index("ix_broker_orders_symbol", table_name="broker_orders")
    op.drop_index("ix_broker_orders_account_id", table_name="broker_orders")
    op.drop_index("ix_broker_orders_workspace", table_name="broker_orders")
    op.drop_table("broker_orders")
    op.drop_index("ix_broker_accounts_status", table_name="broker_accounts")
    op.drop_index("ix_broker_accounts_workspace", table_name="broker_accounts")
    op.drop_table("broker_accounts")
