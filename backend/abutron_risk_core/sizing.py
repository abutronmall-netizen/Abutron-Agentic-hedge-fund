"""Fail-closed FX conversion and volatility-/stop-risk-capped lot sizing.

Replaces equity-band ladders, min-lot floor overrides, and stale ``EURUSD -> 1.0``
fallbacks with pure, deterministic arithmetic that refuses bad/stale inputs and
always floors down to broker ``volume_step``.
"""
from __future__ import annotations

import math
from decimal import ROUND_FLOOR, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .codes import SafetyLimitSubCode
from .models import AccountLimits

# Plausible sanity bands for FX spot quotes (rejects corrupt 0 / 100x / inverted ticks).
_DIRECT_USD_QUOTE_BOUNDS: dict[str, tuple[float, float]] = {
    "EUR": (0.50, 2.50),
    "GBP": (0.70, 3.00),
    "AUD": (0.35, 1.50),
    "NZD": (0.30, 1.40),
}
_INVERSE_USD_QUOTE_BOUNDS: dict[str, tuple[float, float]] = {
    "JPY": (60.0, 260.0),
    "CHF": (0.45, 2.00),
    "CAD": (0.80, 2.20),
}


class FxConversionError(ValueError):
    """Raised when an account currency cannot be converted to USD fail-closed."""

    def __init__(self, sub_code: SafetyLimitSubCode, message: str) -> None:
        super().__init__(message)
        self.sub_code = sub_code
        self.message = message


class SizingResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed: bool
    volume_lots: float = 0.0
    unclamped_volume_lots: float = 0.0
    sub_code: SafetyLimitSubCode | None = None
    reason: str
    binding_constraint: Literal[
        "per_trade_risk",
        "aggregate_open_risk",
        "volatility_notional",
        "broker_volume_max",
        "min_lot_cap_breach",
        "invalid_input",
    ]
    buffered_loss_per_lot_usd: float = 0.0
    buffered_order_risk_usd: float = 0.0
    buffered_order_risk_pct: float = 0.0


def fail_closed_usd_per_ccy(
    account_currency: str,
    *,
    bid: float | None = None,
    ask: float | None = None,
    quote_age_seconds: float | None = None,
    max_age_seconds: float = 60.0,
    max_future_skew_seconds: float = 5.0,
) -> float:
    """Return USD value of 1 unit of ``account_currency`` or raise ``FxConversionError``.

    Never substitutes ``1.0`` when a non-USD quote is missing, stale, inverted, or out
    of sanity bounds.
    """
    ccy = account_currency.strip().upper()
    if ccy == "USD":
        return 1.0
    if ccy == "USC":
        return 0.01
    if ccy not in _DIRECT_USD_QUOTE_BOUNDS and ccy not in _INVERSE_USD_QUOTE_BOUNDS:
        raise FxConversionError(
            SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT,
            f"Unsupported account currency {ccy!r} for USD conversion (fail closed)",
        )
    if bid is None or ask is None or quote_age_seconds is None:
        raise FxConversionError(
            SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT,
            f"Missing live FX quote or timestamp for {ccy}/USD conversion (no 1.0 fallback)",
        )
    if not (math.isfinite(bid) and math.isfinite(ask) and math.isfinite(quote_age_seconds)):
        raise FxConversionError(
            SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
            f"Non-finite FX quote or age for {ccy}/USD conversion",
        )
    if quote_age_seconds > max_age_seconds or quote_age_seconds < -max_future_skew_seconds:
        raise FxConversionError(
            SafetyLimitSubCode.ERR_STALE_MARKET_OR_ACCOUNT_FEED,
            f"FX quote for {ccy}/USD is stale or future-dated ({quote_age_seconds:.1f}s; max {max_age_seconds:.1f}s)",
        )
    if bid <= 0 or ask < bid:
        raise FxConversionError(
            SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
            f"Inverted or non-positive FX quote for {ccy}/USD: bid={bid}, ask={ask}",
        )
    mid = (bid + ask) / 2.0
    if ccy in _DIRECT_USD_QUOTE_BOUNDS:
        lo, hi = _DIRECT_USD_QUOTE_BOUNDS[ccy]
        if not (lo <= mid <= hi):
            raise FxConversionError(
                SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
                f"Direct quote {ccy}USD mid={mid:.6f} outside sanity bounds [{lo}, {hi}]",
            )
        return round(mid, 6)

    lo, hi = _INVERSE_USD_QUOTE_BOUNDS[ccy]
    if not (lo <= mid <= hi):
        raise FxConversionError(
            SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
            f"Inverse quote USD{ccy} mid={mid:.6f} outside sanity bounds [{lo}, {hi}]",
        )
    return round(1.0 / mid, 8)


def _floor_to_step(raw_value: float, step: float) -> Decimal:
    dec_step = Decimal(str(step))
    dec_val = Decimal(str(raw_value))
    return (dec_val / dec_step).to_integral_value(rounding=ROUND_FLOOR) * dec_step


def compute_safe_lot_size(
    *,
    equity_usd: float,
    entry_price: float,
    stop_price: float,
    tick_size: float,
    tick_value_loss_usd: float,
    volume_min: float,
    volume_step: float,
    volume_max: float,
    limits: AccountLimits,
    remaining_open_risk_usd: float | None = None,
    notional_per_lot_usd: float | None = None,
    p90_daily_vol: float | None = None,
    max_notional_x_p90_vol_pct: float | None = None,
) -> SizingResult:
    """Compute the largest broker-step lot meeting ALL risk caps, never rounding up.

    If even ``volume_min`` exceeds any cap (including after ``slippage_cost_buffer_pct``),
    returns ``allowed=False`` with ``ERR_MIN_LOT_EXCEEDS_RISK_CAP`` — no min-lot floor
    or equity-ladder override exists.
    """
    required = {
        "equity_usd": equity_usd,
        "entry_price": entry_price,
        "stop_price": stop_price,
        "tick_size": tick_size,
        "tick_value_loss_usd": tick_value_loss_usd,
        "volume_min": volume_min,
        "volume_step": volume_step,
        "volume_max": volume_max,
    }
    for name, val in required.items():
        if not math.isfinite(val) or val <= 0:
            return SizingResult(
                allowed=False,
                sub_code=SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
                reason=f"Invalid {name}: {val!r} (must be finite and > 0)",
                binding_constraint="invalid_input",
            )
    if volume_max < volume_min:
        return SizingResult(
            allowed=False,
            sub_code=SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
            reason=f"volume_max ({volume_max}) is below volume_min ({volume_min})",
            binding_constraint="invalid_input",
        )

    stop_dist = abs(entry_price - stop_price)
    if stop_dist <= 0:
        return SizingResult(
            allowed=False,
            sub_code=SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
            reason="Stop-loss price equals entry price (zero stop distance)",
            binding_constraint="invalid_input",
        )

    raw_loss_per_lot = (stop_dist / tick_size) * tick_value_loss_usd
    buffered_lpl = raw_loss_per_lot * (1.0 + limits.slippage_cost_buffer_pct)
    if not math.isfinite(buffered_lpl) or buffered_lpl <= 0:
        return SizingResult(
            allowed=False,
            sub_code=SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
            reason="Computed buffered loss per lot is invalid or non-positive",
            binding_constraint="invalid_input",
        )

    per_trade_budget_usd = equity_usd * limits.max_risk_per_trade_pct / 100.0
    candidates: list[tuple[float, Literal["per_trade_risk", "aggregate_open_risk", "volatility_notional", "broker_volume_max"]]] = [
        (per_trade_budget_usd / buffered_lpl, "per_trade_risk"),
        (volume_max, "broker_volume_max"),
    ]

    if remaining_open_risk_usd is not None:
        if not math.isfinite(remaining_open_risk_usd):
            return SizingResult(
                allowed=False,
                sub_code=SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
                reason="remaining_open_risk_usd must be finite",
                binding_constraint="invalid_input",
            )
        if remaining_open_risk_usd <= 0:
            return SizingResult(
                allowed=False,
                sub_code=SafetyLimitSubCode.ERR_AGGREGATE_OPEN_RISK_EXCEEDED,
                reason="No remaining aggregate open-risk budget across account positions",
                binding_constraint="aggregate_open_risk",
                buffered_loss_per_lot_usd=round(buffered_lpl, 6),
            )
        candidates.append((remaining_open_risk_usd / buffered_lpl, "aggregate_open_risk"))

    if notional_per_lot_usd is not None or p90_daily_vol is not None or max_notional_x_p90_vol_pct is not None:
        if (
            notional_per_lot_usd is None
            or p90_daily_vol is None
            or max_notional_x_p90_vol_pct is None
            or not all(math.isfinite(v) and v > 0 for v in (notional_per_lot_usd, p90_daily_vol, max_notional_x_p90_vol_pct))
        ):
            return SizingResult(
                allowed=False,
                sub_code=SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT,
                reason="Volatility-capped sizing requires positive finite notional_per_lot_usd, p90_daily_vol, and max_notional_x_p90_vol_pct",
                binding_constraint="invalid_input",
            )
        vol_budget_usd = equity_usd * max_notional_x_p90_vol_pct / 100.0
        candidates.append((vol_budget_usd / (notional_per_lot_usd * p90_daily_vol), "volatility_notional"))

    unclamped_vol, binding = min(candidates, key=lambda pair: pair[0])
    floored_vol = float(_floor_to_step(max(0.0, unclamped_vol), volume_step))
    max_floored = float(_floor_to_step(volume_max, volume_step))
    floored_vol = min(floored_vol, max_floored)

    if floored_vol + 1e-12 < volume_min:
        min_risk_usd = volume_min * buffered_lpl
        min_risk_pct = (min_risk_usd / equity_usd) * 100.0
        sub_code = (
            SafetyLimitSubCode.ERR_VOL_ADJUSTED_SIZE_EXCEEDED
            if binding == "volatility_notional"
            else (
                SafetyLimitSubCode.ERR_AGGREGATE_OPEN_RISK_EXCEEDED
                if binding == "aggregate_open_risk"
                else SafetyLimitSubCode.ERR_MIN_LOT_EXCEEDS_RISK_CAP
            )
        )
        return SizingResult(
            allowed=False,
            volume_lots=0.0,
            unclamped_volume_lots=round(max(0.0, unclamped_vol), 6),
            sub_code=sub_code,
            reason=(
                f"Minimum lot {volume_min} breaches {binding} cap "
                f"(buffered min-lot risk {min_risk_pct:.3f}% vs trade cap {limits.max_risk_per_trade_pct:.3f}%; floor overrides disabled)"
            ),
            binding_constraint="min_lot_cap_breach",
            buffered_loss_per_lot_usd=round(buffered_lpl, 6),
            buffered_order_risk_usd=round(min_risk_usd, 4),
            buffered_order_risk_pct=round(min_risk_pct, 4),
        )

    order_risk_usd = floored_vol * buffered_lpl
    order_risk_pct = (order_risk_usd / equity_usd) * 100.0
    return SizingResult(
        allowed=True,
        volume_lots=floored_vol,
        unclamped_volume_lots=round(unclamped_vol, 6),
        sub_code=None,
        reason=f"Safe floored volume {floored_vol} ({order_risk_pct:.3f}% buffered risk; bound by {binding})",
        binding_constraint=binding,
        buffered_loss_per_lot_usd=round(buffered_lpl, 6),
        buffered_order_risk_usd=round(order_risk_usd, 4),
        buffered_order_risk_pct=round(order_risk_pct, 4),
    )
