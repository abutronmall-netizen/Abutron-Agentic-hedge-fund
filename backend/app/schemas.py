from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel


class ResearchRunCreate(BaseModel):
    ticker: str = Field(min_length=1, max_length=16)
    objective: str = Field(default="Full company analysis", max_length=1000)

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
