from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from abutron_risk_core.models import (
    AccountLimits,
    AccountRiskState,
    BucketLimit,
    InstrumentLegOverride,
    OrderIntent,
    Tier,
    VolatilityScalingConfig,
)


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


class BrokerAccountInput(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    alias: str = Field(min_length=2, max_length=120)
    broker: Literal["fp_markets", "ic_markets", "justmarkets"]
    platform: Literal["mt5", "ctrader"]
    environment: Literal["demo", "live"] = "demo"
    server: str = Field(default="", max_length=160)
    credential_secret_ref: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,119}$")
    symbol_map: dict[str, str] = Field(default_factory=dict, max_length=20)
    max_order_volume_lots: float = Field(default=0.01, gt=0, le=100)
    max_order_notional: float = Field(default=250, ge=10, le=100_000)
    max_daily_orders: int = Field(default=2, ge=1, le=20)

    @field_validator("alias")
    @classmethod
    def normalize_alias(cls, value: str) -> str:
        normalized = " ".join(value.strip().split())
        if len(normalized) < 2:
            raise ValueError("Broker account alias must contain at least two characters")
        return normalized

    @field_validator("symbol_map")
    @classmethod
    def normalize_symbol_map(cls, value: dict[str, str]) -> dict[str, str]:
        normalized = {key.strip().upper(): target.strip().upper() for key, target in value.items()}
        if any(not key or not target or len(key) > 32 or len(target) > 32 for key, target in normalized.items()):
            raise ValueError("Broker symbol mappings must contain non-empty symbols up to 32 characters")
        return normalized

    @model_validator(mode="after")
    def validate_platform_server(self):
        self.server = self.server.strip()
        if self.platform == "mt5" and not self.server:
            raise ValueError("MT5 accounts require the exact broker server")
        if self.platform == "ctrader" and self.server:
            raise ValueError("cTrader hosts are fixed by the demo/live environment; leave server blank")
        return self


class BrokerOrderValidate(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    client_order_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,31}$")
    symbol: str = Field(min_length=1, max_length=32)
    side: Literal["buy", "sell"]
    volume_lots: float = Field(gt=0, le=100)
    # Every broker order must carry a finite positive protective stop loss.
    stop_loss: float = Field(gt=0)

    @field_validator("stop_loss")
    @classmethod
    def finite_stop_loss(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("stop_loss must be finite")
        return value

    @field_validator("symbol")
    @classmethod
    def normalize_broker_symbol(cls, value: str) -> str:
        normalized = value.upper().strip()
        if not normalized.replace(".", "").replace("-", "").replace("_", "").isalnum():
            raise ValueError("Broker symbol contains unsupported characters")
        return normalized


class BrokerOrderSubmit(BaseModel):
    confirmation: Literal["SEND DEMO ORDER", "SEND LIVE ORDER"]


class BrokerRoutingUpdate(BaseModel):
    enabled: bool


class RiskPolicyUpdate(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    max_drawdown: float = Field(default=12, ge=5, le=25)
    max_position: float = Field(default=5, ge=1, le=20)
    max_daily_loss: float = Field(default=2, ge=1, le=10)
    min_sharpe: float = Field(default=0.8, ge=0.5, le=2)
    require_oos: Literal[True] = True
    cost_stress: bool = True
    demo_only: Literal[True] = True


class FxManifestIssueRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    tier: Tier = "demo"
    # Live manifest signing requires FX_LIVE_MANIFEST_SIGNING_ENABLED=true,
    # tier in ("live_standard", "live_cent"), and explicit pinned connection_ids.
    environment: Literal["demo", "live"] = "demo"
    broker_allowlist: list[str] = Field(default_factory=lambda: ["fp_markets", "ic_markets"], min_length=1, max_length=20)
    connection_ids: list[str] = Field(default_factory=list, max_length=50)
    ttl_hours: int | None = Field(default=None, ge=1, le=168)
    account_limits: AccountLimits | None = None
    exposure_buckets: dict[str, BucketLimit] | None = None
    volatility_scaling: VolatilityScalingConfig | None = None
    instrument_overrides: dict[str, list[InstrumentLegOverride]] = Field(default_factory=dict)


class FxOrderEvaluateRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    tier: Tier = "demo"
    manifest_id: str | None = Field(default=None, max_length=40)
    intent: OrderIntent
    state: AccountRiskState


class ApiMessage(BaseModel):
    message: str
