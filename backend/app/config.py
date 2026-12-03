from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT_DIR = Path(__file__).resolve().parents[2]


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", f"sqlite:///{ROOT_DIR / 'abutron.db'}")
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
