from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT_DIR = Path(__file__).resolve().parents[2]


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes", "on"}


def normalize_database_url(url: str) -> str:
    """Map provider URLs (Neon/Vercel/Heroku style) to the psycopg3 SQLAlchemy driver."""
    url = url.strip()
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def _database_url() -> str:
    raw = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or f"sqlite:///{ROOT_DIR / 'abutron.db'}"
    return normalize_database_url(raw)


def _paper_automation_worker_enabled() -> bool:
    # Serverless invocations cannot provide a continuous scheduler. Manual
    # paper cycles remain available; long-running deployments may enable it.
    return False if os.getenv("VERCEL") else _bool("PAPER_AUTOMATION_WORKER_ENABLED", True)


@dataclass(frozen=True)
class Settings:
    database_url: str = _database_url()
    # Serverless functions (Vercel) must not hold pooled connections across invocations.
    db_null_pool: bool = _bool("DB_NULL_POOL", bool(os.getenv("VERCEL")))
    auto_create_schema: bool = _bool("AUTO_CREATE_SCHEMA", True)
    environment: str = os.getenv("ENVIRONMENT", "development")
    data_provider: str = os.getenv("DATA_PROVIDER", "fixture")
    agent_provider: str = os.getenv("AGENT_PROVIDER", "deterministic")
    model_name: str = os.getenv("MODEL_NAME", "deterministic-research-v1")
    model_base_url: str = os.getenv("MODEL_BASE_URL", "http://localhost:11434/v1")
    model_api_key: str = os.getenv("MODEL_API_KEY", "")
    model_timeout_seconds: float = float(os.getenv("MODEL_TIMEOUT_SECONDS", "45"))
    model_max_output_tokens: int = int(os.getenv("MODEL_MAX_OUTPUT_TOKENS", "1400"))
    model_cost_budget_usd: float = float(os.getenv("MODEL_COST_BUDGET_USD", "0.25"))
    run_cost_budget_usd: float = float(os.getenv("RUN_COST_BUDGET_USD", "1.00"))
    max_active_runs: int = int(os.getenv("MAX_ACTIVE_RUNS", "3"))
    run_timeout_seconds: float = float(os.getenv("RUN_TIMEOUT_SECONDS", "300"))
    model_input_cost_per_million: float = float(os.getenv("MODEL_INPUT_COST_PER_MILLION", "0"))
    model_output_cost_per_million: float = float(os.getenv("MODEL_OUTPUT_COST_PER_MILLION", "0"))
    agent_step_delay_seconds: float = float(os.getenv("AGENT_STEP_DELAY_SECONDS", "0.2"))
    default_workspace: str = os.getenv("DEFAULT_WORKSPACE", "alpha-lab")
    auth_mode: str = os.getenv("AUTH_MODE", "oidc" if _bool("OIDC_ENABLED", False) else "demo")
    api_key: str = os.getenv("ABUTRON_API_KEY", "")
    http_timeout_seconds: float = float(os.getenv("HTTP_TIMEOUT_SECONDS", "25"))
    worker_enabled: bool = _bool("WORKER_ENABLED", True)
    worker_poll_seconds: float = float(os.getenv("WORKER_POLL_SECONDS", "0.5"))
    job_lock_timeout_seconds: int = int(os.getenv("JOB_LOCK_TIMEOUT_SECONDS", "600"))
    job_inline_execution: bool = _bool("JOB_INLINE_EXECUTION", False)
    paper_automation_worker_enabled: bool = _paper_automation_worker_enabled()
    paper_automation_poll_seconds: float = float(os.getenv("PAPER_AUTOMATION_POLL_SECONDS", "1"))
    paper_automation_lease_seconds: int = int(os.getenv("PAPER_AUTOMATION_LEASE_SECONDS", "120"))
    broker_demo_execution_enabled: bool = _bool("BROKER_DEMO_EXECUTION_ENABLED", False)
    broker_live_execution_enabled: bool = _bool("BROKER_LIVE_EXECUTION_ENABLED", False)
    broker_live_confirm_phrase: str = os.getenv("BROKER_LIVE_CONFIRM_PHRASE", "")
    broker_live_allow_file: str = os.getenv("BROKER_LIVE_ALLOW_FILE", "")
    broker_live_kill_file: str = os.getenv("BROKER_LIVE_KILL_FILE", "")
    broker_connection_ttl_seconds: int = int(os.getenv("BROKER_CONNECTION_TTL_SECONDS", "900"))
    broker_order_recovery_seconds: int = int(os.getenv("BROKER_ORDER_RECOVERY_SECONDS", "120"))
    fx_risk_signing_private_key_pem: str = os.getenv("FX_RISK_SIGNING_PRIVATE_KEY_PEM", "")
    fx_risk_manifest_ttl_hours: int = int(os.getenv("FX_RISK_MANIFEST_TTL_HOURS", "24"))
    fx_live_manifest_signing_enabled: bool = _bool("FX_LIVE_MANIFEST_SIGNING_ENABLED", False)
    # Applies to DEMO orders only. Live orders ALWAYS run in enforcing (fail-closed) mode.
    fx_risk_enforcement_mode: str = os.getenv("FX_RISK_ENFORCEMENT_MODE", "shadow").strip().lower()
    # Optional JSON telemetry snapshot supplying news blackout, p90 daily vol, equity watermarks,
    # open positions, and non-USD FX rates (missing/stale fields fail closed on live orders).
    fx_risk_telemetry_file: str = os.getenv("FX_RISK_TELEMETRY_FILE", "")
    # Optional read-only operator-seeded baseline JSON ({account_id: {day_start_equity_usd, high_water_mark_usd, currency}})
    # catching losses that happened before the control plane first connected.
    fx_risk_baseline_file: str = os.getenv("FX_RISK_BASELINE_FILE", "")
    notification_webhook_url: str = os.getenv("NOTIFICATION_WEBHOOK_URL", "")
    notification_webhook_secret: str = os.getenv("NOTIFICATION_WEBHOOK_SECRET", "")
    rate_limit_read_per_minute: int = int(os.getenv("RATE_LIMIT_READ_PER_MINUTE", "240"))
    rate_limit_write_per_minute: int = int(os.getenv("RATE_LIMIT_WRITE_PER_MINUTE", "60"))
    api_rate_limit_per_minute: int = int(os.getenv("API_RATE_LIMIT_PER_MINUTE", "240"))
    research_rate_limit: int = int(os.getenv("RESEARCH_RATE_LIMIT_PER_HOUR", "20"))
    workspace_daily_cost_budget_usd: float = float(os.getenv("WORKSPACE_DAILY_COST_BUDGET_USD", "10"))
    oidc_enabled: bool = _bool("OIDC_ENABLED", False)
    oidc_issuer: str = os.getenv("OIDC_ISSUER", "")
    oidc_audience: str = os.getenv("OIDC_AUDIENCE", "")
    oidc_client_id: str = os.getenv("OIDC_CLIENT_ID", "")
    oidc_client_secret: str = os.getenv("OIDC_CLIENT_SECRET", "")
    oidc_redirect_uri: str = os.getenv("OIDC_REDIRECT_URI", "http://localhost:8000/api/v1/auth/oidc/callback")
    oidc_provider_name: str = os.getenv("OIDC_PROVIDER_NAME", "Organization SSO")
    oidc_jwks_url: str = os.getenv("OIDC_JWKS_URL", "")
    oidc_workspace_claim: str = os.getenv("OIDC_WORKSPACE_CLAIM", "workspace")
    oidc_groups_claim: str = os.getenv("OIDC_GROUPS_CLAIM", "groups")
    oidc_workspace_allowlist: tuple[str, ...] = tuple(item.strip() for item in os.getenv("OIDC_WORKSPACE_ALLOWLIST", "").split(",") if item.strip())
    oidc_admin_group: str = os.getenv("OIDC_ADMIN_GROUP", "abutron-admins")
    oidc_researcher_group: str = os.getenv("OIDC_RESEARCHER_GROUP", "abutron-researchers")
    session_ttl_hours: int = int(os.getenv("SESSION_TTL_HOURS", "12"))
    audit_export_s3_bucket: str = os.getenv("AUDIT_EXPORT_S3_BUCKET", "")
    audit_export_s3_prefix: str = os.getenv("AUDIT_EXPORT_S3_PREFIX", "abutron/audit")
    audit_export_retention_days: int = int(os.getenv("AUDIT_EXPORT_RETENTION_DAYS", "2555"))
    provider_cache_ttl_seconds: int = int(os.getenv("PROVIDER_CACHE_TTL_SECONDS", "900"))
    provider_max_attempts: int = int(os.getenv("PROVIDER_MAX_ATTEMPTS", "3"))
    provider_stale_if_error_seconds: int = int(os.getenv("PROVIDER_STALE_IF_ERROR_SECONDS", "86400"))
    audit_export_s3_endpoint: str = os.getenv("AUDIT_EXPORT_S3_ENDPOINT", "")
    audit_export_s3_region: str = os.getenv("AUDIT_EXPORT_S3_REGION", os.getenv("AWS_REGION", "us-east-1"))
    researcher_api_key: str = os.getenv("ABUTRON_RESEARCHER_KEY", "")
    admin_api_key: str = os.getenv("ABUTRON_ADMIN_KEY", "")
    scheduler_enabled: bool = _bool("SCHEDULER_ENABLED")
    scheduler_time_utc: str = os.getenv("SCHEDULER_TIME_UTC", "02:30")
    scheduler_tickers: tuple[str, ...] = tuple(
        item.strip().upper() for item in os.getenv("SCHEDULER_TICKERS", "NVDA").split(",") if item.strip()
    )
    public_data_user_agent: str = os.getenv(
        "PUBLIC_DATA_USER_AGENT", "AbutronResearch/0.2 research-contact@example.invalid"
    )
    frontend_dist: Path = Path(os.getenv("FRONTEND_DIST", str(ROOT_DIR / "dist")))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")


settings = Settings()
