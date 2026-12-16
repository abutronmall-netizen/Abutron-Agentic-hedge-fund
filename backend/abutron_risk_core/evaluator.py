"""Deterministic, sequential, fail-closed FX risk evaluator."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from .codes import ERROR_CODE, SafetyLimitSubCode
from .instruments import UnknownInstrumentError, decompose_symbol
from .models import (
    AccountRiskState,
    OrderIntent,
    RiskCheckResult,
    RiskVerdict,
    SignedRiskPolicyManifest,
)
from .signing import verify_manifest

MAX_FUTURE_SKEW_SECONDS = 5.0


def _age_seconds(now: datetime, ts: datetime) -> float:
    return (now - ts.astimezone(timezone.utc)).total_seconds()


def _deny(
    *,
    manifest: SignedRiskPolicyManifest,
    evaluated_at: datetime,
    checks: list[RiskCheckResult],
    metrics: dict[str, Any],
    sub_code: SafetyLimitSubCode,
    reason: str,
) -> RiskVerdict:
    return RiskVerdict(
        allowed=False,
        decision="DENY",
        error_code=ERROR_CODE,
        sub_code=sub_code,
        reason=reason,
        policy_version=manifest.manifest.policy_version,
        policy_seq=manifest.manifest.policy_seq,
        key_id=manifest.key_id,
        evaluated_at=evaluated_at,
        checks=checks,
        metrics=metrics,
    )


def _record(
    checks: list[RiskCheckResult],
    step: int,
    name: str,
    passed: bool,
    message: str,
    sub_code: SafetyLimitSubCode | None = None,
    details: dict[str, Any] | None = None,
) -> RiskCheckResult:
    result = RiskCheckResult(
        step=step,
        name=name,
        passed=passed,
        sub_code=None if passed else sub_code,
        message=message,
        details=details or {},
    )
    checks.append(result)
    return result


def evaluate_order_intent(
    signed_manifest: SignedRiskPolicyManifest,
    intent: OrderIntent,
    state: AccountRiskState,
    trusted_public_keys: dict[str, bytes],
    *,
    now: datetime | None = None,
    min_policy_seq: int = 0,
    allow_live: bool = False,
) -> RiskVerdict:
    """Evaluate a proposed order intent against a signed fail-closed policy manifest.

    Every missing, stale, tampered, unknown, or breached condition yields ``DENY`` with
    a standardized ``SAFETY_LIMIT_EXCEEDED`` sub-code. ``allow_live`` defaults to
    ``False`` so control-plane environments cannot accidentally approve live routing.
    """
    evaluated_at = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
    manifest = signed_manifest.manifest
    limits = manifest.account_limits
    scope = manifest.scope
    vol_cfg = manifest.volatility_scaling
    checks: list[RiskCheckResult] = []
    metrics: dict[str, Any] = {}

    # Step 0: Kill switch / emergency stop
    if state.kill_switch_active:
        msg = "Kill switch or emergency stop is active"
        _record(checks, 0, "kill_switch", False, msg, SafetyLimitSubCode.ERR_KILL_SWITCH_ACTIVE)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_KILL_SWITCH_ACTIVE, reason=msg)
    _record(checks, 0, "kill_switch", True, "No kill switch active")

    # Step 1: Policy signature, expiry, and anti-rollback
    ok, sig_code, sig_msg = verify_manifest(
        signed_manifest,
        trusted_public_keys,
        now=evaluated_at,
        min_policy_seq=min_policy_seq,
    )
    _record(checks, 1, "policy_integrity", ok, sig_msg, sig_code)
    if not ok and sig_code is not None:
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=sig_code, reason=sig_msg)

    # Step 2: Live lock, scope, and account identity consistency
    if not allow_live and (intent.environment == "live" or state.environment == "live" or scope.environment == "live"):
        msg = "Live order routing is hard-locked in this evaluator context"
        _record(checks, 2, "scope_and_live_lock", False, msg, SafetyLimitSubCode.ERR_LIVE_ROUTING_LOCKED)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_LIVE_ROUTING_LOCKED, reason=msg)
    if scope.environment == "live":
        if scope.tier not in ("live_standard", "live_cent"):
            msg = f"Live manifest must use tier 'live_standard' or 'live_cent' (got {scope.tier!r})"
            _record(checks, 2, "scope_and_live_lock", False, msg, SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH)
            return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH, reason=msg)
        if not scope.connection_ids:
            msg = "Live manifest must explicitly pin connection_ids (wildcard live scope is forbidden)"
            _record(checks, 2, "scope_and_live_lock", False, msg, SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH)
            return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH, reason=msg)
    if (
        intent.broker != state.broker
        or intent.environment != state.environment
        or intent.connection_id != state.connection_id
    ):
        msg = "Order intent broker/environment/connection does not match account state"
        _record(checks, 2, "scope_and_live_lock", False, msg, SafetyLimitSubCode.ERR_ACCOUNT_MISMATCH)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_ACCOUNT_MISMATCH, reason=msg)
    if (
        state.broker not in scope.broker_allowlist
        or state.environment != scope.environment
        or (scope.connection_ids and state.connection_id not in scope.connection_ids)
    ):
        msg = "Account is outside the signed manifest broker/environment/connection scope"
        _record(checks, 2, "scope_and_live_lock", False, msg, SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH, reason=msg)
    _record(checks, 2, "scope_and_live_lock", True, f"Account scoped to {state.broker}/{state.environment}")

    # Step 3: Market hours, required inputs, and telemetry freshness
    if not state.market_open:
        msg = "Market is closed; order evaluation blocked without triggering stale-feed alert"
        _record(checks, 3, "market_and_freshness", False, msg, SafetyLimitSubCode.ERR_MARKET_CLOSED)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_MARKET_CLOSED, reason=msg)

    missing_fields: list[str] = []
    if intent.stop_loss_risk_usd is None:
        missing_fields.append("stop_loss_risk_usd")
    if intent.p90_daily_vol is None:
        missing_fields.append("p90_daily_vol")
    if intent.quote_at is None:
        missing_fields.append("quote_at")
    if intent.vol_at is None:
        missing_fields.append("vol_at")
    if state.account_currency != "USD" and state.account_currency_fx_at is None:
        missing_fields.append("account_currency_fx_at")
    if missing_fields:
        msg = f"Missing required fail-closed inputs: {', '.join(missing_fields)}"
        _record(checks, 3, "market_and_freshness", False, msg, SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT, {"missing": missing_fields})
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT, reason=msg)

    account_age = _age_seconds(evaluated_at, state.snapshot_at)
    quote_age = _age_seconds(evaluated_at, intent.quote_at)  # type: ignore[arg-type]
    vol_age = _age_seconds(evaluated_at, intent.vol_at)  # type: ignore[arg-type]
    fx_age = _age_seconds(evaluated_at, state.account_currency_fx_at) if state.account_currency != "USD" else 0.0  # type: ignore[arg-type]
    metrics.update({
        "account_age_seconds": round(account_age, 2),
        "quote_age_seconds": round(quote_age, 2),
        "vol_age_seconds": round(vol_age, 2),
        "fx_age_seconds": round(fx_age, 2),
    })

    stale_reasons: list[str] = []
    if account_age > vol_cfg.max_account_age_seconds or account_age < -MAX_FUTURE_SKEW_SECONDS:
        stale_reasons.append(f"account_snapshot={account_age:.1f}s (max {vol_cfg.max_account_age_seconds}s)")
    if quote_age > vol_cfg.stale_feed_max_seconds or quote_age < -MAX_FUTURE_SKEW_SECONDS:
        stale_reasons.append(f"quote={quote_age:.1f}s (max {vol_cfg.stale_feed_max_seconds}s)")
    if vol_age > vol_cfg.stale_feed_max_seconds or vol_age < -MAX_FUTURE_SKEW_SECONDS:
        stale_reasons.append(f"p90_vol={vol_age:.1f}s (max {vol_cfg.stale_feed_max_seconds}s)")
    if state.account_currency != "USD" and (fx_age > vol_cfg.stale_feed_max_seconds or fx_age < -MAX_FUTURE_SKEW_SECONDS):
        stale_reasons.append(f"fx_rate={fx_age:.1f}s (max {vol_cfg.stale_feed_max_seconds}s)")
    if stale_reasons:
        msg = f"Stale or future-dated telemetry: {', '.join(stale_reasons)}"
        _record(checks, 3, "market_and_freshness", False, msg, SafetyLimitSubCode.ERR_STALE_MARKET_OR_ACCOUNT_FEED, metrics)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_STALE_MARKET_OR_ACCOUNT_FEED, reason=msg)
    _record(checks, 3, "market_and_freshness", True, "Market open and telemetry fresh")

    # Step 4: News blackout and spread-to-stop quality check
    if vol_cfg.require_news_clear:
        if state.news_blackout_active is None:
            msg = "News blackout status is unknown while require_news_clear=True"
            _record(checks, 4, "news_and_spread", False, msg, SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT)
            return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT, reason=msg)
        if state.news_blackout_active:
            msg = state.news_reason or "High-impact news blackout window is active"
            _record(checks, 4, "news_and_spread", False, msg, SafetyLimitSubCode.ERR_NEWS_BLACKOUT_ACTIVE)
            return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_NEWS_BLACKOUT_ACTIVE, reason=msg)

    if intent.stop_distance is not None:
        if intent.stop_distance <= 0:
            msg = "stop_distance must be strictly positive"
            _record(checks, 4, "news_and_spread", False, msg, SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT)
            return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT, reason=msg)
        if intent.spread is not None:
            spread_ratio = intent.spread / intent.stop_distance
            metrics["spread_to_stop_fraction"] = round(spread_ratio, 4)
            if spread_ratio > limits.max_spread_to_stop_fraction:
                msg = f"Spread/stop ratio {spread_ratio:.2%} exceeds limit {limits.max_spread_to_stop_fraction:.2%}"
                _record(checks, 4, "news_and_spread", False, msg, SafetyLimitSubCode.ERR_SPREAD_TOO_WIDE, {"spread_to_stop_fraction": spread_ratio})
                return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_SPREAD_TOO_WIDE, reason=msg)
    _record(checks, 4, "news_and_spread", True, "News window clear and spread within bounds")

    # Step 5: Per-trade stop risk (USD + slippage/commission buffer; NO min-lot floor overrides)
    if intent.stop_loss_risk_usd <= 0:  # type: ignore[operator]
        msg = "stop_loss_risk_usd must be strictly positive for opening orders"
        _record(checks, 5, "per_trade_stop_risk", False, msg, SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT, reason=msg)
    buffered_order_risk_usd = intent.stop_loss_risk_usd * (1.0 + limits.slippage_cost_buffer_pct)  # type: ignore[operator]
    order_risk_pct = (buffered_order_risk_usd / state.equity_usd) * 100.0
    metrics["order_stop_risk_usd_buffered"] = round(buffered_order_risk_usd, 4)
    metrics["order_stop_risk_pct"] = round(order_risk_pct, 4)
    if order_risk_pct > limits.max_risk_per_trade_pct + 1e-12:
        is_min_lot = intent.volume_min_lots is not None and intent.volume_lots <= intent.volume_min_lots + 1e-12
        code = SafetyLimitSubCode.ERR_MIN_LOT_EXCEEDS_RISK_CAP if is_min_lot else SafetyLimitSubCode.ERR_TRADE_RISK_CAP_EXCEEDED
        msg = (
            f"Minimum lot risk {order_risk_pct:.3f}% exceeds cap {limits.max_risk_per_trade_pct:.3f}% (floor overrides disabled)"
            if is_min_lot
            else f"Per-trade buffered stop risk {order_risk_pct:.3f}% exceeds cap {limits.max_risk_per_trade_pct:.3f}%"
        )
        _record(checks, 5, "per_trade_stop_risk", False, msg, code, {"order_risk_pct": order_risk_pct, "limit_pct": limits.max_risk_per_trade_pct})
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=code, reason=msg)
    _record(checks, 5, "per_trade_stop_risk", True, f"Order stop risk {order_risk_pct:.3f}% <= {limits.max_risk_per_trade_pct:.3f}%")

    # Step 6: Aggregate open + pending + in-flight stop risk (ALL magics), position count, daily orders
    unverified_positions = [pos.symbol for pos in state.open_positions if pos.stop_risk_usd is None]
    if unverified_positions:
        msg = f"Existing positions/orders lack verified stop_risk_usd: {', '.join(unverified_positions)}"
        _record(checks, 6, "aggregate_open_risk", False, msg, SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT, {"symbols": unverified_positions})
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT, reason=msg)

    existing_open_risk_usd = sum(pos.stop_risk_usd or 0.0 for pos in state.open_positions)
    projected_open_risk_pct = ((existing_open_risk_usd + buffered_order_risk_usd) / state.equity_usd) * 100.0
    projected_positions = len(state.open_positions) + 1
    projected_daily_orders = state.daily_orders_count + 1
    metrics.update({
        "existing_open_risk_usd": round(existing_open_risk_usd, 4),
        "projected_open_risk_pct": round(projected_open_risk_pct, 4),
        "projected_open_positions": projected_positions,
        "projected_daily_orders": projected_daily_orders,
    })

    if projected_open_risk_pct > limits.max_aggregate_open_risk_pct + 1e-12:
        msg = f"Projected aggregate open stop risk {projected_open_risk_pct:.3f}% exceeds cap {limits.max_aggregate_open_risk_pct:.3f}%"
        _record(checks, 6, "aggregate_open_risk", False, msg, SafetyLimitSubCode.ERR_AGGREGATE_OPEN_RISK_EXCEEDED)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_AGGREGATE_OPEN_RISK_EXCEEDED, reason=msg)
    if projected_positions > limits.max_open_positions:
        msg = f"Projected open/pending positions {projected_positions} exceeds cap {limits.max_open_positions}"
        _record(checks, 6, "aggregate_open_risk", False, msg, SafetyLimitSubCode.ERR_MAX_OPEN_POSITIONS_EXCEEDED)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_MAX_OPEN_POSITIONS_EXCEEDED, reason=msg)
    if projected_daily_orders > limits.max_daily_orders:
        msg = f"Projected daily orders {projected_daily_orders} exceeds cap {limits.max_daily_orders}"
        _record(checks, 6, "aggregate_open_risk", False, msg, SafetyLimitSubCode.ERR_MAX_DAILY_ORDERS_EXCEEDED)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_MAX_DAILY_ORDERS_EXCEEDED, reason=msg)
    _record(checks, 6, "aggregate_open_risk", True, f"Aggregate stop risk {projected_open_risk_pct:.3f}% <= {limits.max_aggregate_open_risk_pct:.3f}%")

    # Step 7: Volatility-scaled notional cap (dimensionless p90 daily TR / close)
    order_vol_pct = (intent.notional_usd * intent.p90_daily_vol) / state.equity_usd * 100.0  # type: ignore[operator]
    metrics["order_vol_adjusted_pct"] = round(order_vol_pct, 4)
    if order_vol_pct > vol_cfg.max_notional_x_p90_vol_pct + 1e-12:
        msg = f"Volatility-scaled order notional {order_vol_pct:.3f}% exceeds cap {vol_cfg.max_notional_x_p90_vol_pct:.3f}%"
        _record(checks, 7, "vol_adjusted_notional", False, msg, SafetyLimitSubCode.ERR_VOL_ADJUSTED_SIZE_EXCEEDED)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_VOL_ADJUSTED_SIZE_EXCEEDED, reason=msg)
    _record(checks, 7, "vol_adjusted_notional", True, f"Vol-adjusted notional {order_vol_pct:.3f}% <= {vol_cfg.max_notional_x_p90_vol_pct:.3f}%")

    # Step 8: Gross & net currency/cluster bucket exposure (vol-weighted % of equity)
    overrides = {
        sym: [(item.bucket, item.weight) for item in legs]
        for sym, legs in manifest.instrument_overrides.items()
    }
    missing_pos_vol = [pos.symbol for pos in state.open_positions if pos.p90_daily_vol is None]
    if missing_pos_vol:
        msg = f"Existing positions lack p90_daily_vol for bucket aggregation: {', '.join(missing_pos_vol)}"
        _record(checks, 8, "currency_cluster_buckets", False, msg, SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT, reason=msg)

    gross_by_bucket: dict[str, float] = defaultdict(float)
    net_by_bucket: dict[str, float] = defaultdict(float)

    try:
        for pos in state.open_positions:
            legs = decompose_symbol(pos.symbol, pos.side, overrides)
            pos_vol_pct = (pos.notional_usd * pos.p90_daily_vol) / state.equity_usd * 100.0  # type: ignore[operator]
            for bucket, weight in legs:
                contribution = pos_vol_pct * weight
                gross_by_bucket[bucket] += abs(contribution)
                net_by_bucket[bucket] += contribution
        intent_legs = decompose_symbol(intent.symbol, intent.side, overrides)
        for bucket, weight in intent_legs:
            contribution = order_vol_pct * weight
            gross_by_bucket[bucket] += abs(contribution)
            net_by_bucket[bucket] += contribution
    except UnknownInstrumentError as exc:
        msg = str(exc)
        _record(checks, 8, "currency_cluster_buckets", False, msg, SafetyLimitSubCode.ERR_UNKNOWN_INSTRUMENT)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_UNKNOWN_INSTRUMENT, reason=msg)

    metrics["buckets"] = {
        bucket: {"gross_pct": round(gross_by_bucket[bucket], 4), "net_pct": round(net_by_bucket[bucket], 4)}
        for bucket in sorted(gross_by_bucket)
    }

    for bucket in sorted(gross_by_bucket):
        limit = manifest.exposure_buckets.get(bucket)
        if limit is None:
            msg = f"No configured exposure limit for risk bucket {bucket!r} (fail closed)"
            _record(checks, 8, "currency_cluster_buckets", False, msg, SafetyLimitSubCode.ERR_CURRENCY_BUCKET_CAP_EXCEEDED, {"bucket": bucket})
            return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_CURRENCY_BUCKET_CAP_EXCEEDED, reason=msg)
        gross_pct = gross_by_bucket[bucket]
        net_pct = abs(net_by_bucket[bucket])
        if gross_pct > limit.max_gross_vol_weighted_pct + 1e-12:
            msg = f"Bucket {bucket} gross vol-weighted exposure {gross_pct:.3f}% exceeds cap {limit.max_gross_vol_weighted_pct:.3f}%"
            _record(checks, 8, "currency_cluster_buckets", False, msg, SafetyLimitSubCode.ERR_CURRENCY_BUCKET_CAP_EXCEEDED, {"bucket": bucket, "gross_pct": gross_pct, "limit_pct": limit.max_gross_vol_weighted_pct})
            return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_CURRENCY_BUCKET_CAP_EXCEEDED, reason=msg)
        if net_pct > limit.max_net_vol_weighted_pct + 1e-12:
            msg = f"Bucket {bucket} net vol-weighted exposure {net_pct:.3f}% exceeds cap {limit.max_net_vol_weighted_pct:.3f}%"
            _record(checks, 8, "currency_cluster_buckets", False, msg, SafetyLimitSubCode.ERR_CURRENCY_BUCKET_CAP_EXCEEDED, {"bucket": bucket, "net_pct": net_pct, "limit_pct": limit.max_net_vol_weighted_pct})
            return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_CURRENCY_BUCKET_CAP_EXCEEDED, reason=msg)
    _record(checks, 8, "currency_cluster_buckets", True, "All gross and net currency/cluster buckets within limits")

    # Step 9: Cash-flow-adjusted daily loss and drawdown circuit breakers
    daily_pnl_usd = (
        state.realized_and_floating_pnl_today_usd
        if state.realized_and_floating_pnl_today_usd is not None
        else (state.equity_usd - state.day_start_equity_usd) - state.net_cash_flows_today_usd
    )
    daily_loss_pct = max(0.0, (-daily_pnl_usd / state.day_start_equity_usd) * 100.0)
    drawdown_pct = max(0.0, ((state.high_water_mark_usd - state.equity_usd) / state.high_water_mark_usd) * 100.0)
    metrics.update({
        "daily_pnl_usd": round(daily_pnl_usd, 4),
        "daily_loss_pct": round(daily_loss_pct, 4),
        "drawdown_pct": round(drawdown_pct, 4),
    })

    if daily_loss_pct >= limits.max_daily_loss_pct - 1e-12:
        msg = f"Daily loss {daily_loss_pct:.3f}% breached limit {limits.max_daily_loss_pct:.3f}%"
        _record(checks, 9, "daily_loss_and_drawdown", False, msg, SafetyLimitSubCode.ERR_DAILY_LOSS_LIMIT_BREACHED)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_DAILY_LOSS_LIMIT_BREACHED, reason=msg)
    if drawdown_pct >= limits.max_drawdown_pct - 1e-12:
        msg = f"Drawdown {drawdown_pct:.3f}% breached limit {limits.max_drawdown_pct:.3f}%"
        _record(checks, 9, "daily_loss_and_drawdown", False, msg, SafetyLimitSubCode.ERR_MAX_DRAWDOWN_BREACHED)
        return _deny(manifest=signed_manifest, evaluated_at=evaluated_at, checks=checks, metrics=metrics, sub_code=SafetyLimitSubCode.ERR_MAX_DRAWDOWN_BREACHED, reason=msg)
    _record(checks, 9, "daily_loss_and_drawdown", True, f"Daily loss {daily_loss_pct:.3f}% and drawdown {drawdown_pct:.3f}% within limits")

    return RiskVerdict(
        allowed=True,
        decision="ALLOW",
        error_code=None,
        sub_code=None,
        reason="All fail-closed FX risk checks passed",
        policy_version=manifest.policy_version,
        policy_seq=manifest.policy_seq,
        key_id=signed_manifest.key_id,
        evaluated_at=evaluated_at,
        checks=checks,
        metrics=metrics,
    )
