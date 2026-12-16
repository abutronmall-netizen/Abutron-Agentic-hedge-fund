"""Add immutable Ed25519-signed FX risk policy manifests table

Revision ID: f6c2a8e41b93
Revises: e5b9d3a71c42
Create Date: 2026-12-15 23:20:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f6c2a8e41b93"
down_revision: Union[str, None] = "e5b9d3a71c42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "risk_policy_manifests",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("tier", sa.String(24), nullable=False),
        sa.Column("environment", sa.String(10), nullable=False),
        sa.Column("policy_version", sa.String(80), nullable=False),
        sa.Column("policy_seq", sa.Integer(), nullable=False),
        sa.Column("key_id", sa.String(80), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("manifest_json", sa.JSON(), nullable=False),
        sa.Column("signature_b64", sa.String(256), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("payload_sha256"),
        sa.UniqueConstraint("workspace", "tier", "policy_seq", name="uq_fx_manifest_workspace_tier_seq"),
    )
    op.create_index("ix_risk_policy_manifests_workspace", "risk_policy_manifests", ["workspace"], unique=False)
    op.create_index("ix_risk_policy_manifests_tier", "risk_policy_manifests", ["tier"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_risk_policy_manifests_tier", table_name="risk_policy_manifests")
    op.drop_index("ix_risk_policy_manifests_workspace", table_name="risk_policy_manifests")
    op.drop_table("risk_policy_manifests")
