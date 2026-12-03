"""Trade plans: direction, entry zone, stop (swing / ATR), 3R target, 0.5%-risk sizing.

Research only. A plan is a *description* of what the Research OS would do; nothing
here sizes a real order or reaches a broker. ``ORDERS_SENT`` stays 0 in the report.
The stop/target shape mirrors the MACROSS runners (M15 fractal swing stop, 3R target,
minimum-stop rule) so plans can be compared with what the runners decide.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass

from ..data.broker_files import Bar, BrokerSnapshot
from .scanner import atr

RISK_FRACTION = 0.005  # 0.5% of equity per plan
TARGET_R = 3.0
PLAN_MIN_CONFIDENCE = 0.45
FRACTAL_N = 2
FRACTAL_LOOKBACK = 40
MIN_STOP_ATR_M15 = 1.0
FALLBACK_STOP_ATR_M15 = 1.5
MAX_STOP_ATR_H1 = 3.0
SWING_BUFFER_ATR_M15 = 0.1
PULLBACK_ATR_M15 = 0.5
WIDE_SPREAD_STOP_FRACTION = 0.25


@dataclass(frozen=True)
class Spec:
    contract_size: float
    tick_size: float
    tick_value_loss: float  # account-currency (USD) loss for one tick on one lot
    volume_min: float
    volume_step: float
    volume_max: float
    digits: int
    source: str  # EXPORT | PROXY_FP | STANDARD

    def loss_per_lot(self, distance: float) -> float:
        if self.tick_size > 0 and self.tick_value_loss > 0:
            return distance / self.tick_size * self.tick_value_loss
        return distance * self.contract_size

    def as_proxy(self) -> "Spec":
        return Spec(self.contract_size, self.tick_size, self.tick_value_loss, self.volume_min,
                    self.volume_step, self.volume_max, self.digits, "PROXY_FP")


def _spec_from(d: dict, source: str) -> Spec | None:
    try:
        return Spec(float(d["contract_size"]), float(d["tick_size"]), float(d["tick_value_loss"]),
                    float(d["volume_min"]), float(d["volume_step"]), float(d["volume_max"]),
                    int(d.get("digits", 5)), source)
    except (KeyError, TypeError, ValueError):
        return None


def load_specs(ctx_dir: str, broker_key: str) -> dict[str, Spec]:
    """Read ``specs-<broker_key>.json`` (staged by stage_ctx.py): {canonical: spec dict}."""
    path = os.path.join(ctx_dir, f"specs-{broker_key}.json")
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    out = {}
    for sym, d in (raw.get("instruments") or {}).items():
        sp = _spec_from(d, "EXPORT")
        if sp:
            out[sym] = sp
    return out


def swing_level(bars: list[Bar], side: str) -> float | None:
    """Most recent fractal (N=2) swing low for BUY / swing high for SELL on closed bars."""
    seg = bars[-FRACTAL_LOOKBACK:]
    n = FRACTAL_N
    for i in range(len(seg) - n - 1, n - 1, -1):
        window = seg[i - n:i + n + 1]
        if side == "BUY" and seg[i].low == min(b.low for b in window):
            return seg[i].low
        if side == "SELL" and seg[i].high == max(b.high for b in window):
            return seg[i].high
    return None


def _floor_step(x: float, step: float) -> float:
    if step <= 0:
        return x
    return math.floor(x / step + 1e-9) * step


def size_for(spec: Spec, distance: float, equity: float) -> dict:
    risk = equity * RISK_FRACTION
    per_lot = spec.loss_per_lot(distance)
    out = {"equity": round(equity, 2), "risk_usd": round(risk, 2), "flags": []}
    if per_lot <= 0:
        out.update(lots=0.0, flags=["NO_RISK_MODEL"])
        return out
    lots = min(_floor_step(risk / per_lot, spec.volume_step), spec.volume_max)
    if lots < spec.volume_min - 1e-12:
        min_risk = spec.volume_min * per_lot
        out.update(lots=0.0, min_lot_risk_usd=round(min_risk, 2), min_lot_risk_pct=round(min_risk / equity * 100, 2) if equity else None)
        out["flags"].append("BELOW_MIN_LOT")
        return out
    out.update(lots=round(lots, 8), actual_risk_usd=round(lots * per_lot, 2))
    if spec.source != "EXPORT":
        out["flags"].append("SPEC_" + spec.source)
    return out


def build_plan(scan_sym: dict, snap: BrokerSnapshot, spec: Spec | None, accounts: list[dict], now_utc: float) -> dict:
    canon = scan_sym["symbol"]
    per_tf = snap.bars.get(canon, {})
    quote = snap.quotes.get(canon)
    fresh = scan_sym["freshness"]
    signal = scan_sym["signal"]
    conf = scan_sym["confidence"]
    trend = scan_sym["trend"]
    reasons: list[str] = []
    plan: dict = {"symbol": canon, "direction": "NONE", "status": "NO_TRADE", "confidence": conf,
                  "trend": trend, "reasons": reasons, "spec_source": spec.source if spec else "MISSING"}
    if quote is None or not per_tf.get("M15") or not per_tf.get("H1"):
        plan["status"] = "NO_DATA"
        reasons.append("NO_QUOTE_OR_BARS")
        return plan
    spread = max(0.0, quote.ask - quote.bid)
    plan["spread"] = _r(spread, spec)
    if not fresh["quote_fresh"]:
        reasons.append("QUOTE_STALE")
    if "M15" not in fresh["fresh_timeframes"] or "H1" not in fresh["fresh_timeframes"]:
        reasons.append("BARS_STALE")
    for tf in ("H4", "H1", "M15", "M5"):
        reasons.append(f"TREND_{tf}_{trend.get(tf, 'NO_DATA')}")
    if signal not in ("BUY_BIAS", "SELL_BIAS"):
        reasons.append("NO_H4_H1_ALIGNMENT")
        return plan
    side = "BUY" if signal == "BUY_BIAS" else "SELL"
    want = "UP" if side == "BUY" else "DOWN"
    reasons.append("H4_H1_ALIGNED")
    reasons.append("M15_ALIGNED" if trend.get("M15") == want else "M15_NOT_ALIGNED")
    entry = quote.ask if side == "BUY" else quote.bid
    atr_m15 = atr(per_tf["M15"], 14)
    atr_h1 = atr(per_tf["H1"], 14)
    if atr_m15 <= 0 or atr_h1 <= 0:
        plan["status"] = "NO_DATA"
        reasons.append("ATR_UNAVAILABLE")
        return plan
    swing = swing_level(per_tf["M15"], side)
    buffer = SWING_BUFFER_ATR_M15 * atr_m15
    min_dist = max(MIN_STOP_ATR_M15 * atr_m15, 3 * spread)
    max_dist = MAX_STOP_ATR_H1 * atr_h1
    dist = None
    if swing is not None:
        raw = (entry - (swing - buffer)) if side == "BUY" else ((swing + buffer) - entry)
        if raw > 0:
            dist = raw
            reasons.append("STOP_SWING_M15")
    if dist is None:
        dist = FALLBACK_STOP_ATR_M15 * atr_m15
        reasons.append("STOP_ATR_FALLBACK")
    if dist < min_dist:
        dist = min_dist
        reasons.append("STOP_MIN_RULE")
    if dist > max_dist:
        dist = max_dist
        reasons.append("STOP_CAPPED_ATR_H1")
    stop = entry - dist if side == "BUY" else entry + dist
    target = entry + TARGET_R * dist if side == "BUY" else entry - TARGET_R * dist
    pull = entry - PULLBACK_ATR_M15 * atr_m15 if side == "BUY" else entry + PULLBACK_ATR_M15 * atr_m15
    if spread > WIDE_SPREAD_STOP_FRACTION * dist:
        reasons.append("SPREAD_WIDE")
    stale = "QUOTE_STALE" in reasons or "BARS_STALE" in reasons
    if stale:
        status = "STALE"
    elif conf >= PLAN_MIN_CONFIDENCE:
        status = "PLAN"
    else:
        status = "WATCH"
        reasons.append("LOW_CONFIDENCE")
    plan.update(
        direction=side, status=status,
        entry=_r(entry, spec), entry_zone={"market": _r(entry, spec), "pullback": _r(pull, spec)},
        stop=_r(stop, spec), target=_r(target, spec), stop_distance=_r(dist, spec), r_multiple=TARGET_R,
        atr_m15=_r(atr_m15, spec), atr_h1=_r(atr_h1, spec),
        swing_m15=_r(swing, spec) if swing is not None else None,
    )
    if spec is not None:
        plan["sizing"] = [dict(label=a["label"], **size_for(spec, dist, float(a["equity"]))) for a in accounts]
        plan["risk_per_lot_usd"] = round(spec.loss_per_lot(dist), 2)
    else:
        plan["sizing"] = []
        reasons.append("NO_SPEC_NO_SIZING")
    return plan


def _r(x: float | None, spec: Spec | None) -> float | None:
    if x is None:
        return None
    return round(x, spec.digits if spec else 5)
