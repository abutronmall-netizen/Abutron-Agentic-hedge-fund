"""Deterministic trend scanner over broker-file snapshots.

Research only. This module computes trend direction, a directional bias and a
confidence score per symbol. It never sizes, routes or submits anything, and it
imports nothing that can reach a broker. ``ORDERS_SENT`` is a constant 0.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from ..data.broker_files import TF_SECONDS, Bar, BrokerSnapshot, utc_iso
from ..data.symbol_map import V9_UNIVERSE

SCHEMA = "abutron.research_os.v1"
PROVIDER = "deterministic"
ORDERS_SENT = 0
SCAN_TIMEFRAMES = ("M5", "M15", "H1", "H4")
TF_WEIGHTS = {"M5": 0.1, "M15": 0.2, "H1": 0.3, "H4": 0.4}
FAST, SLOW, ATR_N, SLOPE_N = 20, 50, 14, 5
QUOTE_MAX_AGE_S = 330
MIN_BARS = SLOW + SLOPE_N


@dataclass
class TrendResult:
    direction: str  # UP | DOWN | FLAT | NO_DATA
    strength: float
    bars: int
    last_bar_utc: int | None
    fresh: bool


def ema(values: list[float], n: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (n + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(out[-1] + k * (v - out[-1]))
    return out


def atr(bars: list[Bar], n: int) -> float:
    if len(bars) < 2:
        return 0.0
    trs = []
    for prev, cur in zip(bars, bars[1:]):
        trs.append(max(cur.high - cur.low, abs(cur.high - prev.close), abs(cur.low - prev.close)))
    window = trs[-n:]
    return sum(window) / len(window)


def classify(bars: list[Bar], tf: str, now_utc: float) -> TrendResult:
    last = bars[-1].open_utc if bars else None
    # A bar is fresh if it opened within two of its own periods (plus a feed grace).
    fresh = last is not None and (now_utc - last) <= 2 * TF_SECONDS[tf] + QUOTE_MAX_AGE_S
    if len(bars) < MIN_BARS:
        return TrendResult("NO_DATA", 0.0, len(bars), last, fresh)
    closes = [b.close for b in bars]
    fast, slow = ema(closes, FAST), ema(closes, SLOW)
    a = atr(bars, ATR_N) or 1e-12
    slope = (fast[-1] - fast[-1 - SLOPE_N]) / a
    spread = (fast[-1] - slow[-1]) / a
    close = closes[-1]
    if close > fast[-1] > slow[-1] and slope > 0:
        direction = "UP"
    elif close < fast[-1] < slow[-1] and slope < 0:
        direction = "DOWN"
    else:
        direction = "FLAT"
    strength = round(min(1.0, abs(spread) / 2.0), 3) if direction != "FLAT" else 0.0
    return TrendResult(direction, strength, len(bars), last, fresh)


def _bias(trends: dict[str, TrendResult]) -> tuple[str, float, float]:
    score = 0.0
    for tf, w in TF_WEIGHTS.items():
        t = trends.get(tf)
        if t is None:
            continue
        sign = 1 if t.direction == "UP" else -1 if t.direction == "DOWN" else 0
        score += w * sign * (0.5 + 0.5 * t.strength)
    usable = [t for t in trends.values() if t.direction != "NO_DATA"]
    fresh_share = sum(1 for t in usable if t.fresh) / len(TF_WEIGHTS) if usable else 0.0
    h4, h1 = trends.get("H4"), trends.get("H1")
    aligned_up = bool(h4 and h1 and h4.direction == h1.direction == "UP")
    aligned_down = bool(h4 and h1 and h4.direction == h1.direction == "DOWN")
    if score >= 0.4 and aligned_up:
        signal = "BUY_BIAS"
    elif score <= -0.4 and aligned_down:
        signal = "SELL_BIAS"
    else:
        signal = "NEUTRAL"
    confidence = round(min(1.0, abs(score)) * fresh_share, 3)
    return signal, round(score, 3), confidence


def scan_snapshot(snapshot: BrokerSnapshot, now_utc: float | None = None) -> dict:
    now = time.time() if now_utc is None else now_utc
    symbols = []
    for inst in V9_UNIVERSE:
        entry = inst.broker_symbol(snapshot.broker)
        if entry is None:
            continue
        per_tf = snapshot.bars.get(inst.canonical, {})
        trends = {tf: classify(per_tf.get(tf, []), tf, now) for tf in SCAN_TIMEFRAMES}
        signal, score, confidence = _bias(trends)
        quote = snapshot.quotes.get(inst.canonical)
        quote_age = round(now - quote.ts_utc) if quote else None
        symbols.append(
            {
                "symbol": inst.canonical,
                "broker_symbol": entry.symbol,
                "asset_class": inst.asset_class,
                "trend": {tf: t.direction for tf, t in trends.items()},
                "trend_strength": {tf: t.strength for tf, t in trends.items()},
                "signal": signal,
                "score": score,
                "confidence": confidence,
                "freshness": {
                    "quote_age_s": quote_age,
                    "quote_fresh": quote_age is not None and quote_age <= QUOTE_MAX_AGE_S,
                    "last_bar_utc": {tf: (utc_iso(t.last_bar_utc) if t.last_bar_utc else None) for tf, t in trends.items()},
                    "bars": {tf: t.bars for tf, t in trends.items()},
                    "fresh_timeframes": [tf for tf, t in trends.items() if t.fresh],
                },
            }
        )
    fresh_quotes = sum(1 for s in symbols if s["freshness"]["quote_fresh"])
    return {
        "broker": snapshot.broker,
        "environment": snapshot.environment,
        "feed_written_at_utc": utc_iso(snapshot.written_utc),
        "feed_age_s": round(now - snapshot.written_utc),
        "broker_utc_offset_h": snapshot.broker_utc_offset_s // 3600,
        "symbol_count": len(symbols),
        "fresh_quotes": fresh_quotes,
        "status": "OK" if symbols and fresh_quotes == len(symbols) else ("STALE_OR_MARKET_CLOSED" if symbols else "NO_DATA"),
        "unmapped_symbols": snapshot.unmapped_symbols,
        "symbols": symbols,
    }


def build_report(scans: list[dict], now_utc: float | None = None, pending_brokers: list[str] | None = None) -> dict:
    now = time.time() if now_utc is None else now_utc
    return {
        "schema": SCHEMA,
        "generated_at": utc_iso(now),
        "provider": PROVIDER,
        "mode": "RESEARCH_ONLY",
        "orders_sent": ORDERS_SENT,
        "execution_enabled": False,
        "cost_usd": 0,
        "method": f"EMA{FAST}/EMA{SLOW} + EMA{FAST} slope over {SLOPE_N} bars (ATR{ATR_N}-normalised); bias weights {TF_WEIGHTS}; BUY/SELL bias needs H4 and H1 aligned",
        "brokers": scans,
        "pending_brokers": pending_brokers or [],
        "disclaimer": "Research signals only. Not an order, not advice. No broker account is read or traded by this scanner.",
    }


def public_view(report: dict) -> dict:
    """General market-trend view safe for client pages: no accounts, paths or servers."""
    out = {k: report[k] for k in ("schema", "generated_at", "provider", "mode", "orders_sent", "disclaimer")}
    out["markets"] = []
    for scan in report["brokers"]:
        out["markets"].append(
            {
                "broker": scan["broker"],
                "status": scan["status"],
                "feed_age_s": scan["feed_age_s"],
                "symbols": [
                    {
                        "symbol": s["symbol"],
                        "asset_class": s["asset_class"],
                        "trend": s["trend"],
                        "signal": s["signal"],
                        "confidence": s["confidence"],
                        "quote_fresh": s["freshness"]["quote_fresh"],
                    }
                    for s in scan["symbols"]
                ],
            }
        )
    out["pending_brokers"] = report.get("pending_brokers", [])
    return out
