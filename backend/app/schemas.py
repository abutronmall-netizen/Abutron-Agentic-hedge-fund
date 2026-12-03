from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel


class ResearchRunCreate(BaseModel):
    ticker: str = Field(min_length=1, max_length=16)
    objective: str = Field(default="Full company analysis", max_length=1000)
    as_of: datetime | None = None

    @field_validator("as_of")
    @classmethod
    def validate_as_of(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        normalized = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if normalized > datetime.now(timezone.utc):
            raise ValueError("Research as-of time cannot be in the future")
        return normalized

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        normalized = value.upper().strip()
        if not normalized.replace(".", "").replace("-", "").isalnum():
            raise ValueError("Ticker contains unsupported characters")
        return normalized


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source_key: int
    title: str
    source_type: str
    published_at: str
    locator: str
    excerpt: str
    url: str | None
    content_hash: str
    source_metadata: dict
    valid_time: datetime | None
    recorded_at: datetime


class AgentOutputOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    role: str
    display_name: str
    status: str
    stance: str
    confidence: int
    summary: str
    source_ids: list[int]
    tool_trace: list[dict]
    model: str
    input_tokens: int
    output_tokens: int


class ResearchRunOut(BaseModel):
    id: str
    ticker: str
    objective: str
    workspace: str
    created_by: str
    as_of: datetime | None
    status: str
    provider: str
    model: str
    data_snapshot: str
    report: dict
    cost_usd: float
    error: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    sources: list[SourceOut]
    agents: list[AgentOutputOut]
    approval: str | None


class ApprovalCreate(BaseModel):
    decision: Literal["approved", "changes"]
    note: str = Field(default="", max_length=2000)


class BacktestCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    family: Literal["Momentum", "Mean reversion", "Breakout"] = "Momentum"
    lookback: int = Field(default=20, ge=5, le=120)
    threshold: float = Field(default=1, ge=0, le=20)
    fee_bps: float = Field(default=5, ge=0, le=100)
    seed: int = 42


class PaperOrderCreate(BaseModel):
    symbol: str = Field(min_length=1, max_length=16)
    side: Literal["buy", "sell"]
    quantity: float = Field(gt=0, le=1_000_000)

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        return value.upper().strip()


class PaperOrderDecision(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=1000)


class RunComparisonCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    left_run_id: str = Field(min_length=1, max_length=40)
    right_run_id: str = Field(min_length=1, max_length=40)


class CommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


class ReviewTaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(default="", max_length=5000)
    assignee: str = Field(min_length=1, max_length=120)
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    due_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class ReviewTaskUpdate(BaseModel):
    status: Literal["open", "in_progress", "blocked", "done"]


class PaperAutomationPolicyUpdate(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    enabled: bool = False
    strategy: Literal["momentum", "mean_reversion"] = "momentum"
    symbols: list[Literal["NVDA", "MSFT", "AVGO"]] = Field(default_factory=lambda: ["NVDA", "MSFT", "AVGO"], min_length=1, max_length=3)
    max_order_notional: float = Field(default=250, ge=10, le=10_000)
    max_trades_per_day: int = Field(default=2, ge=1, le=20)
    interval_seconds: int = Field(default=300, ge=30, le=3600)

    @field_validator("symbols")
    @classmethod
    def unique_symbols(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Automation symbols must be unique")
        return value


class RiskPolicyUpdate(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    max_drawdown: float = Field(default=12, ge=5, le=25)
    max_position: float = Field(default=5, ge=1, le=20)
    max_daily_loss: float = Field(default=2, ge=1, le=10)
    min_sharpe: float = Field(default=0.8, ge=0.5, le=2)
    require_oos: Literal[True] = True
    cost_stress: bool = True
    demo_only: Literal[True] = True


class ApiMessage(BaseModel):
    message: str
