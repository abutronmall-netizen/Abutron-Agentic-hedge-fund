"""Strict Pydantic v2 schemas for signed risk policies, order intents, and verdicts."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .codes import ERROR_CODE, SafetyLimitSubCode

Tier = Literal["demo", "live_standard", "live_cent"]
Environment = Literal["demo", "live"]


def _require_utc_aware(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware UTC")
    return value.astimezone(timezone.utc)


def _require_finite(value: float, field_name: str) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{field_name} must be finite")
    return value


class BucketLimit(BaseModel):
    """Vol-weighted leg exposure limits as % of equity at p90 1-day move.

    Formula per leg: ``(|leg_notional_usd| * p90_daily_vol) / equity_usd * 100``.
    Both gross and net exposure are capped so imperfectly correlated legs cannot
    cancel silently on paper.
    """

    model_config = ConfigDict(extra="forbid")

    max_gross_vol_weighted_pct: float = Field(gt=0, le=50)
    max_net_vol_weighted_pct: float = Field(gt=0, le=50)

    @model_validator(mode="after")
    def validate_net_le_gross(self) -> BucketLimit:
        _require_finite(self.max_gross_vol_weighted_pct, "max_gross_vol_weighted_pct")
        _require_finite(self.max_net_vol_weighted_pct, "max_net_vol_weighted_pct")
        if self.max_net_vol_weighted_pct > self.max_gross_vol_weighted_pct:
            raise ValueError("max_net_vol_weighted_pct cannot exceed max_gross_vol_weighted_pct")
        return self


def default_exposure_buckets() -> dict[str, BucketLimit]:
    return {
        "USD": BucketLimit(max_gross_vol_weighted_pct=4.0, max_net_vol_weighted_pct=2.0),
        "EUR": BucketLimit(max_gross_vol_weighted_pct=3.0, max_net_vol_weighted_pct=1.5),
        "GBP": BucketLimit(max_gross_vol_weighted_pct=2.5, max_net_vol_weighted_pct=1.5),
        "AUD": BucketLimit(max_gross_vol_weighted_pct=2.5, max_net_vol_weighted_pct=1.5),
        "NZD": BucketLimit(max_gross_vol_weighted_pct=2.0, max_net_vol_weighted_pct=1.25),
        "JPY": BucketLimit(max_gross_vol_weighted_pct=3.0, max_net_vol_weighted_pct=1.5),
        "CHF": BucketLimit(max_gross_vol_weighted_pct=2.5, max_net_vol_weighted_pct=1.5),
        "CAD": BucketLimit(max_gross_vol_weighted_pct=2.5, max_net_vol_weighted_pct=1.5),
        "XAU_METALS": BucketLimit(max_gross_vol_weighted_pct=2.0, max_net_vol_weighted_pct=1.0),
        "EQUITY_INDICES": BucketLimit(max_gross_vol_weighted_pct=2.5, max_net_vol_weighted_pct=1.25),
        "ENERGY": BucketLimit(max_gross_vol_weighted_pct=2.0, max_net_vol_weighted_pct=1.0),
        "CRYPTO": BucketLimit(max_gross_vol_weighted_pct=2.0, max_net_vol_weighted_pct=1.0),
        "SYNTH_VOL": BucketLimit(max_gross_vol_weighted_pct=1.5, max_net_vol_weighted_pct=1.0),
    }


class AccountLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_risk_per_trade_pct: float = Field(gt=0, le=2.0)
    max_aggregate_open_risk_pct: float = Field(gt=0, le=10.0)
    max_daily_loss_pct: float = Field(gt=0, le=15.0)
    max_drawdown_pct: float = Field(gt=0, le=30.0)
    max_open_positions: int = Field(ge=1, le=20)
    max_daily_orders: int = Field(ge=1, le=100)
    max_spread_to_stop_fraction: float = Field(default=0.25, gt=0, le=0.5)
    slippage_cost_buffer_pct: float = Field(default=0.10, ge=0, le=0.5)
    # Hard-locked False: no min-lot floor or equity-ladder override can bypass risk caps.
    allow_minlot_floor_override: Literal[False] = False

    @model_validator(mode="after")
    def validate_limits(self) -> AccountLimits:
        for name in (
            "max_risk_per_trade_pct",
            "max_aggregate_open_risk_pct",
            "max_daily_loss_pct",
            "max_drawdown_pct",
            "max_spread_to_stop_fraction",
            "slippage_cost_buffer_pct",
        ):
            _require_finite(getattr(self, name), name)
        if self.max_risk_per_trade_pct > self.max_aggregate_open_risk_pct:
            raise ValueError("max_risk_per_trade_pct cannot exceed max_aggregate_open_risk_pct")
        if self.max_daily_loss_pct > self.max_drawdown_pct:
            raise ValueError("max_daily_loss_pct cannot exceed max_drawdown_pct")
        return self


class VolatilityScalingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Dimensionless ratio: p90 of (daily True Range / close), e.g. 0.008 for 0.8%/day.
    metric: Literal["p90_daily_tr_pct"] = "p90_daily_tr_pct"
    stale_feed_max_seconds: int = Field(default=60, ge=5, le=600)
    max_account_age_seconds: int = Field(default=30, ge=5, le=300)
    max_notional_x_p90_vol_pct: float = Field(default=2.0, gt=0, le=20.0)
    daily_reset_utc_hour: int = Field(default=22, ge=0, le=23)
    require_news_clear: bool = True
    news_blackout_before_seconds: int = Field(default=900, ge=0, le=7200)
    news_blackout_after_seconds: int = Field(default=900, ge=0, le=7200)

    @field_validator("max_notional_x_p90_vol_pct")
    @classmethod
    def check_finite(cls, value: float) -> float:
        return _require_finite(value, "max_notional_x_p90_vol_pct")


class RiskPolicyScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace: str = Field(min_length=1, max_length=80)
    tier: Tier = "demo"
    environment: Environment = "demo"
    broker_allowlist: list[str] = Field(min_length=1, max_length=20)
    connection_ids: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("broker_allowlist")
    @classmethod
    def normalize_brokers(cls, value: list[str]) -> list[str]:
        normalized = sorted({item.strip().lower() for item in value if item.strip()})
        if not normalized:
            raise ValueError("broker_allowlist must contain at least one broker")
        return normalized

    @field_validator("connection_ids")
    @classmethod
    def normalize_cids(cls, value: list[str]) -> list[str]:
        return sorted({item.strip() for item in value if item.strip()})


class InstrumentLegOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bucket: str = Field(min_length=1, max_length=40)
    weight: float = Field(gt=-5.0, le=5.0)

    @model_validator(mode="after")
    def validate_weight(self) -> InstrumentLegOverride:
        _require_finite(self.weight, "weight")
        if self.weight == 0:
            raise ValueError("Override leg weight cannot be zero")
        self.bucket = self.bucket.strip().upper()
        return self


class RiskPolicyManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["abutron.risk_policy.v1"] = "abutron.risk_policy.v1"
    policy_version: str = Field(min_length=1, max_length=80)
    policy_seq: int = Field(ge=1)
    issued_at: datetime
    expires_at: datetime
    fail_closed: Literal[True] = True
    scope: RiskPolicyScope
    account_limits: AccountLimits
    exposure_buckets: dict[str, BucketLimit] = Field(default_factory=default_exposure_buckets)
    volatility_scaling: VolatilityScalingConfig = Field(default_factory=VolatilityScalingConfig)
    instrument_overrides: dict[str, list[InstrumentLegOverride]] = Field(default_factory=dict)

    @field_validator("issued_at", "expires_at")
    @classmethod
    def check_utc(cls, value: datetime, info) -> datetime:
        return _require_utc_aware(value, info.field_name)

    @model_validator(mode="after")
    def validate_manifest(self) -> RiskPolicyManifest:
        if self.expires_at <= self.issued_at:
            raise ValueError("expires_at must be strictly after issued_at")
        if not self.exposure_buckets:
            raise ValueError("exposure_buckets must not be empty")
        self.exposure_buckets = {k.strip().upper(): v for k, v in sorted(self.exposure_buckets.items())}
        return self


class SignedRiskPolicyManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manifest: RiskPolicyManifest
    algorithm: Literal["ed25519"] = "ed25519"
    key_id: str = Field(min_length=4, max_length=80)
    payload_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    signature_b64: str = Field(min_length=16, max_length=256)


class OpenPositionRisk(BaseModel):
    """Any open position, pending order, or in-flight order across ALL magics on the account."""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=1, max_length=48)
    side: Literal["buy", "sell"]
    volume_lots: float = Field(gt=0)
    notional_usd: float = Field(gt=0)
    stop_risk_usd: float | None = Field(default=None, ge=0)
    p90_daily_vol: float | None = Field(default=None, gt=0, le=1.0)
    magic: int | None = None
    source: Literal["position", "pending", "in_flight"] = "position"

    @model_validator(mode="after")
    def validate_numbers(self) -> OpenPositionRisk:
        _require_finite(self.volume_lots, "volume_lots")
        _require_finite(self.notional_usd, "notional_usd")
        if self.stop_risk_usd is not None:
            _require_finite(self.stop_risk_usd, "stop_risk_usd")
        if self.p90_daily_vol is not None:
            _require_finite(self.p90_daily_vol, "p90_daily_vol")
        return self


class AccountRiskState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: str = Field(min_length=1, max_length=80)
    broker: str = Field(min_length=1, max_length=60)
    environment: Environment
    account_currency: str = Field(default="USD", min_length=3, max_length=5)
    equity_usd: float = Field(gt=0)
    # Day-start equity at daily_reset_utc_hour (adjusted for cash flows).
    day_start_equity_usd: float = Field(gt=0)
    # High-water mark MUST already reflect cumulative deposits/withdrawals.
    high_water_mark_usd: float = Field(gt=0)
    net_cash_flows_today_usd: float = 0.0
    realized_and_floating_pnl_today_usd: float | None = None
    snapshot_at: datetime
    account_currency_fx_at: datetime | None = None
    open_positions: list[OpenPositionRisk] = Field(default_factory=list)
    daily_orders_count: int = Field(default=0, ge=0)
    kill_switch_active: bool = False
    market_open: bool = True
    # Fail-closed tri-state: False = verified clear, True = blackout active, None = unknown.
    news_blackout_active: bool | None = None
    news_reason: str | None = Field(default=None, max_length=300)

    @field_validator("account_currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("broker")
    @classmethod
    def normalize_broker(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("snapshot_at")
    @classmethod
    def check_snapshot_utc(cls, value: datetime) -> datetime:
        return _require_utc_aware(value, "snapshot_at")

    @field_validator("account_currency_fx_at")
    @classmethod
    def check_fx_utc(cls, value: datetime | None) -> datetime | None:
        return _require_utc_aware(value, "account_currency_fx_at") if value is not None else None

    @model_validator(mode="after")
    def validate_numbers(self) -> AccountRiskState:
        for name in ("equity_usd", "day_start_equity_usd", "high_water_mark_usd", "net_cash_flows_today_usd"):
            _require_finite(getattr(self, name), name)
        if self.realized_and_floating_pnl_today_usd is not None:
            _require_finite(self.realized_and_floating_pnl_today_usd, "realized_and_floating_pnl_today_usd")
        return self


class OrderIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_order_id: str = Field(min_length=1, max_length=80)
    connection_id: str = Field(min_length=1, max_length=80)
    broker: str = Field(min_length=1, max_length=60)
    environment: Environment
    symbol: str = Field(min_length=1, max_length=48)
    side: Literal["buy", "sell"]
    volume_lots: float = Field(gt=0)
    volume_min_lots: float | None = Field(default=None, gt=0)
    notional_usd: float = Field(gt=0)
    # Must come from broker-native OrderCalcProfit(entry -> SL) converted to USD; None fails closed.
    stop_loss_risk_usd: float | None = Field(default=None, ge=0)
    stop_distance: float | None = Field(default=None)
    spread: float | None = Field(default=None, ge=0)
    # Dimensionless p90(daily True Range / close). None fails closed.
    p90_daily_vol: float | None = Field(default=None, gt=0, le=1.0)
    quote_at: datetime | None = None
    vol_at: datetime | None = None

    @field_validator("broker")
    @classmethod
    def normalize_broker(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("quote_at", "vol_at")
    @classmethod
    def check_utc_opt(cls, value: datetime | None, info) -> datetime | None:
        return _require_utc_aware(value, info.field_name) if value is not None else None

    @model_validator(mode="after")
    def validate_numbers(self) -> OrderIntent:
        for name in ("volume_lots", "notional_usd"):
            _require_finite(getattr(self, name), name)
        for name in ("volume_min_lots", "stop_loss_risk_usd", "stop_distance", "spread", "p90_daily_vol"):
            val = getattr(self, name)
            if val is not None:
                _require_finite(val, name)
        return self


class RiskCheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step: int
    name: str
    passed: bool
    sub_code: SafetyLimitSubCode | None = None
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class RiskVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed: bool
    decision: Literal["ALLOW", "DENY"]
    error_code: Literal["SAFETY_LIMIT_EXCEEDED"] | None = None
    sub_code: SafetyLimitSubCode | None = None
    reason: str
    policy_version: str
    policy_seq: int
    key_id: str
    evaluated_at: datetime
    checks: list[RiskCheckResult] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)


def tier_account_limits(tier: Tier) -> AccountLimits:
    """Conservative presets aligned with native_owner_risk_publisher.py and RiskPolicy defaults."""
    if tier == "live_standard":
        return AccountLimits(
            max_risk_per_trade_pct=0.15,
            max_aggregate_open_risk_pct=2.0,
            max_daily_loss_pct=2.0,
            max_drawdown_pct=10.0,
            max_open_positions=3,
            max_daily_orders=10,
            max_spread_to_stop_fraction=0.25,
            slippage_cost_buffer_pct=0.10,
        )
    if tier == "live_cent":
        return AccountLimits(
            max_risk_per_trade_pct=0.20,
            max_aggregate_open_risk_pct=2.0,
            max_daily_loss_pct=2.0,
            max_drawdown_pct=10.0,
            max_open_positions=3,
            max_daily_orders=10,
            max_spread_to_stop_fraction=0.25,
            slippage_cost_buffer_pct=0.10,
        )
    return AccountLimits(
        max_risk_per_trade_pct=0.20,
        max_aggregate_open_risk_pct=2.0,
        max_daily_loss_pct=2.0,
        max_drawdown_pct=12.0,
        max_open_positions=3,
        max_daily_orders=18,
        max_spread_to_stop_fraction=0.25,
        slippage_cost_buffer_pct=0.10,
    )


def tier_volatility_config(tier: Tier) -> VolatilityScalingConfig:
    vol_cap = 2.5 if tier == "demo" else 2.0
    return VolatilityScalingConfig(max_notional_x_p90_vol_pct=vol_cap)


def deny_error_code() -> Literal["SAFETY_LIMIT_EXCEEDED"]:
    return ERROR_CODE  # type: ignore[return-value]
