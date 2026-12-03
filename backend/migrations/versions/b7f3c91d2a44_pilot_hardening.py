"""pilot hardening, workspaces, durable jobs, collaboration, and temporal evidence

Revision ID: b7f3c91d2a44
Revises: ee94eb0eaaeb
Create Date: 2026-12-03 09:30:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b7f3c91d2a44"
down_revision: Union[str, None] = "ee94eb0eaaeb"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _index(name: str, table: str, columns: list[str]) -> None:
    op.create_index(name, table, columns, unique=False)


def upgrade() -> None:
    # Server defaults backfill existing rows without UPDATE, preserving the
    # append-only audit triggers. Existing audit payloads use hash version 1;
    # the ORM explicitly writes version 2 for all new events.
    op.add_column("audit_events", sa.Column("workspace", sa.String(80), nullable=False, server_default="alpha-lab"))
    op.add_column("audit_events", sa.Column("hash_version", sa.Integer(), nullable=False, server_default="1"))
    _index("ix_audit_events_workspace", "audit_events", ["workspace"])
    op.add_column("backtest_records", sa.Column("workspace", sa.String(80), nullable=False, server_default="alpha-lab"))
    _index("ix_backtest_records_workspace", "backtest_records", ["workspace"])
    op.add_column("paper_orders", sa.Column("workspace", sa.String(80), nullable=False, server_default="alpha-lab"))
    _index("ix_paper_orders_workspace", "paper_orders", ["workspace"])
    op.add_column("research_runs", sa.Column("workspace", sa.String(80), nullable=False, server_default="alpha-lab"))
    op.add_column("research_runs", sa.Column("created_by", sa.String(120), nullable=False, server_default="local-researcher"))
    op.add_column("research_runs", sa.Column("as_of", sa.DateTime(timezone=True), nullable=True))
    _index("ix_research_runs_workspace", "research_runs", ["workspace"])
    op.add_column("research_sources", sa.Column("valid_time", sa.DateTime(timezone=True), nullable=True))
    op.add_column("research_sources", sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.current_timestamp()))
    op.execute("UPDATE risk_policies SET id='alpha-lab' WHERE id='default'")

    # Rebuild positions to support the same symbol in isolated workspaces.
    op.rename_table("paper_positions", "paper_positions_legacy")
    op.create_table(
        "paper_positions",
        sa.Column("id", sa.String(100), nullable=False),
        sa.Column("workspace", sa.String(80), nullable=False, server_default="alpha-lab"),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("average_price", sa.Float(), nullable=False),
        sa.Column("reference_price", sa.Float(), nullable=False),
        sa.Column("day_change_pct", sa.Float(), nullable=False),
        sa.Column("beta", sa.Float(), nullable=False),
        sa.Column("signal", sa.String(40), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace", "symbol", name="uq_workspace_position_symbol"),
    )
    op.execute("INSERT INTO paper_positions (id, workspace, symbol, name, quantity, average_price, reference_price, day_change_pct, beta, signal, tags, updated_at) SELECT 'legacy_' || symbol, 'alpha-lab', symbol, name, quantity, average_price, reference_price, day_change_pct, beta, signal, tags, updated_at FROM paper_positions_legacy")
    op.drop_table("paper_positions_legacy")
    _index("ix_paper_positions_workspace", "paper_positions", ["workspace"])
    _index("ix_paper_positions_symbol", "paper_positions", ["symbol"])

    op.create_table(
        "users",
        sa.Column("id", sa.String(160), nullable=False), sa.Column("email", sa.String(240), nullable=False),
        sa.Column("role", sa.String(30), nullable=False), sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.PrimaryKeyConstraint("id"),
    )
    _index("ix_users_email", "users", ["email"])
    _index("ix_users_workspace", "users", ["workspace"])
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.String(40), nullable=False), sa.Column("state_hash", sa.String(64), nullable=True),
        sa.Column("token_hash", sa.String(64), nullable=True), sa.Column("user_id", sa.String(160), nullable=False),
        sa.Column("code_verifier", sa.Text(), nullable=False), sa.Column("actor", sa.String(160), nullable=False),
        sa.Column("role", sa.String(30), nullable=False), sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True), sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("state_hash"), sa.UniqueConstraint("token_hash"),
    )
    op.create_table(
        "rate_limit_buckets",
        sa.Column("id", sa.String(240), nullable=False), sa.Column("subject", sa.String(240), nullable=False),
        sa.Column("endpoint", sa.String(80), nullable=False), sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False), sa.PrimaryKeyConstraint("id"),
    )
    _index("ix_rate_limit_buckets_subject", "rate_limit_buckets", ["subject"])
    _index("ix_rate_limit_buckets_window_start", "rate_limit_buckets", ["window_start"])
    op.create_table(
        "scheduler_locks",
        sa.Column("name", sa.String(80), nullable=False), sa.Column("owner", sa.String(120), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False), sa.PrimaryKeyConstraint("name"),
    )
    _index("ix_scheduler_locks_expires_at", "scheduler_locks", ["expires_at"])
    op.create_table(
        "research_jobs",
        sa.Column("id", sa.String(40), nullable=False), sa.Column("run_id", sa.String(40), nullable=False),
        sa.Column("status", sa.String(20), nullable=False), sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False), sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True), sa.Column("locked_by", sa.String(80), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("run_id"),
    )
    _index("ix_research_jobs_status", "research_jobs", ["status"])
    _index("ix_research_jobs_available_at", "research_jobs", ["available_at"])
    # Preserve unfinished baseline work rather than marking it successful or lost.
    op.execute("INSERT INTO research_jobs (id, run_id, status, attempts, max_attempts, available_at, locked_at, locked_by, last_error, created_at, updated_at) SELECT 'job_migrated_' || id, id, 'queued', 0, 2, CURRENT_TIMESTAMP, NULL, NULL, 'Migrated unfinished baseline run', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP FROM research_runs WHERE status IN ('queued', 'running')")
    op.execute("DELETE FROM research_sources WHERE run_id IN (SELECT id FROM research_runs WHERE status IN ('queued', 'running'))")
    op.execute("UPDATE agent_outputs SET status='queued', stance='', confidence=0, summary='', source_ids='[]', tool_trace='[]', input_tokens=0, output_tokens=0, started_at=NULL, completed_at=NULL WHERE run_id IN (SELECT id FROM research_runs WHERE status IN ('queued', 'running'))")
    op.execute("UPDATE research_runs SET status='queued', data_snapshot='', report='{}', cost_usd=0, started_at=NULL, completed_at=NULL, error=NULL WHERE status IN ('queued', 'running')")
    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), nullable=False), sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("event_type", sa.String(80), nullable=False), sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False), sa.Column("run_id", sa.String(40), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False), sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False), sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False), sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True), sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.PrimaryKeyConstraint("id"),
    )
    _index("ix_notifications_workspace", "notifications", ["workspace"])
    _index("ix_notifications_run_id", "notifications", ["run_id"])
    _index("ix_notifications_status", "notifications", ["status"])
    op.create_table(
        "research_comments",
        sa.Column("id", sa.Integer(), nullable=False), sa.Column("run_id", sa.String(40), nullable=False),
        sa.Column("workspace", sa.String(80), nullable=False), sa.Column("author", sa.String(120), nullable=False),
        sa.Column("body", sa.Text(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"),
    )
    _index("ix_research_comments_run_id", "research_comments", ["run_id"])
    _index("ix_research_comments_workspace", "research_comments", ["workspace"])
    op.create_table(
        "run_comparisons",
        sa.Column("id", sa.String(40), nullable=False), sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("name", sa.String(160), nullable=False), sa.Column("left_run_id", sa.String(40), nullable=False),
        sa.Column("right_run_id", sa.String(40), nullable=False), sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["left_run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["right_run_id"], ["research_runs.id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"),
    )
    _index("ix_run_comparisons_workspace", "run_comparisons", ["workspace"])
    _index("ix_run_comparisons_left_run_id", "run_comparisons", ["left_run_id"])
    _index("ix_run_comparisons_right_run_id", "run_comparisons", ["right_run_id"])
    op.create_table(
        "review_tasks",
        sa.Column("id", sa.String(40), nullable=False), sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("run_id", sa.String(40), nullable=False), sa.Column("title", sa.String(240), nullable=False),
        sa.Column("description", sa.Text(), nullable=False), sa.Column("status", sa.String(20), nullable=False),
        sa.Column("priority", sa.String(20), nullable=False), sa.Column("assignee", sa.String(120), nullable=False),
        sa.Column("due_date", sa.String(10), nullable=True), sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"), sa.PrimaryKeyConstraint("id"),
    )
    _index("ix_review_tasks_workspace", "review_tasks", ["workspace"])
    _index("ix_review_tasks_run_id", "review_tasks", ["run_id"])
    _index("ix_review_tasks_status", "review_tasks", ["status"])
    op.create_table(
        "provider_cache",
        sa.Column("key", sa.String(64), nullable=False), sa.Column("url", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False), sa.Column("content_type", sa.String(160), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False), sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    _index("ix_provider_cache_expires_at", "provider_cache", ["expires_at"])
    op.create_table(
        "audit_exports",
        sa.Column("id", sa.String(40), nullable=False), sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("location", sa.Text(), nullable=False), sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("event_count", sa.Integer(), nullable=False), sa.Column("chain_head", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    _index("ix_audit_exports_workspace", "audit_exports", ["workspace"])


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT COUNT(*) FROM audit_events WHERE hash_version >= 2")).scalar():
        raise RuntimeError("Cannot downgrade a chain containing v2 audit events without destroying hash integrity")
    for table in ("audit_exports", "provider_cache", "review_tasks", "run_comparisons", "research_comments", "notifications", "research_jobs", "scheduler_locks", "rate_limit_buckets", "auth_sessions", "users"):
        op.drop_table(table)
    op.drop_index("ix_paper_positions_symbol", table_name="paper_positions")
    op.drop_index("ix_paper_positions_workspace", table_name="paper_positions")
    op.execute("DELETE FROM paper_positions WHERE workspace <> 'alpha-lab'")
    op.rename_table("paper_positions", "paper_positions_new")
    op.create_table(
        "paper_positions", sa.Column("symbol", sa.String(16), nullable=False), sa.Column("name", sa.String(120), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False), sa.Column("average_price", sa.Float(), nullable=False),
        sa.Column("reference_price", sa.Float(), nullable=False), sa.Column("day_change_pct", sa.Float(), nullable=False),
        sa.Column("beta", sa.Float(), nullable=False), sa.Column("signal", sa.String(40), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False), sa.PrimaryKeyConstraint("symbol"),
    )
    op.execute("INSERT INTO paper_positions SELECT symbol, name, quantity, average_price, reference_price, day_change_pct, beta, signal, tags, updated_at FROM paper_positions_new")
    op.drop_table("paper_positions_new")
    op.execute("UPDATE risk_policies SET id='default' WHERE id='alpha-lab'")
    op.drop_column("research_sources", "recorded_at")
    op.drop_column("research_sources", "valid_time")
    op.drop_index("ix_research_runs_workspace", table_name="research_runs")
    op.drop_column("research_runs", "as_of")
    op.drop_column("research_runs", "created_by")
    op.drop_column("research_runs", "workspace")
    op.drop_index("ix_paper_orders_workspace", table_name="paper_orders")
    op.drop_column("paper_orders", "workspace")
    op.drop_index("ix_backtest_records_workspace", table_name="backtest_records")
    op.drop_column("backtest_records", "workspace")
    op.drop_index("ix_audit_events_workspace", table_name="audit_events")
    op.drop_column("audit_events", "hash_version")
    op.drop_column("audit_events", "workspace")
