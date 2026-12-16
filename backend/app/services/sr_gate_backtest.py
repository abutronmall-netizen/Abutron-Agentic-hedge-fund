"""Hardened M15/H1/H4 S/R Rejection Gate backtester (research-only, 12-symbol registry).

Implements the exact non-discretionary rules specified for cross-asset S/R gate evaluation:
- **Strict confirmation lag:** H1/H4 swing highs/lows at bar ``T`` activate ONLY at the close of
  bar ``T + swing_right`` (default ``2``: +2h on H1, +8h on H4).
- **Strictly closed HTF bars:** M15 signal bar ``i`` closing at ``t_close`` only reads H1/H4 bars
  with ``htf_close_ts <= t_close`` (zero intra-bar leakage).
- **20/50 EMA + ATR(14) 5-bar slope filter:** down iff ``close < ema20 < ema50`` and
  ``(ema20[k] - ema20[k-5]) / atr14[k] < -slope_threshold`` (mirror for up). Both H4 and H1 must agree.
- **Pierced-zone invalidation:** deactivate resistance on ``close > zone.top``, support on
  ``close < zone.bottom`` before checking rejection.
- **Mechanical M15 rejection:** wick enters zone + close back outside in trade direction, plus
  either ``>= 50%`` zone-side rejection wick (pin bar) OR real-body engulfing of previous bar.
- **Stop floor:** ``max(zone_far_edge + 0.1*ATR(M15) distance, min_stop_atr_mult*ATR(M15))``.
- **Asymmetric Bid/Ask execution:** input bars are Bid. Long enters on Ask (``Bid + spread``) and
  exits on Bid; short enters on Bid and exits on Ask (``Bid + spread``). Includes FX rollover
  spread widening (21:00–23:00 UTC), daily rollover swap (Wednesday 3×), commission per side,
  and 48h timeout.
- **Cross-asset safe exits:** ``single_3r``, ``partial_be_r`` (50% @ +1.5R + cost-adjusted BE +
  50% @ +3.0R), and ``partial_50_100_pips`` (FX majors only; rejects ``TP1 < 1.0R``). Trailing
  stops are deliberately excluded so entry and exit changes remain isolated.
- **Rolling walk-forward + 2× cost stress + concurrent exposure tracking** across the 12 symbols.

Strictly research-only: never connected to broker adapters, ``fx_risk.py``, or ``abutron_risk_core``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from .structure import OHLCBar

AssetClass = Literal["fx_major", "gold", "oil", "index"]
ExitModel = Literal["single_3r", "partial_be_r", "partial_50_100_pips"]
TrendState = Literal["up", "down", "flat"]


@dataclass(frozen=True)
class SymbolSpec:
    symbol: str
    asset_class: AssetClass
    pip_size: float | None  # None for non-FX where fixed pips are disallowed
    default_spread_price: float
    swap_long_price_per_day: float = 0.0   # cost per unit price (>0 means fee paid)
    swap_short_price_per_day: float = 0.0
    rollover_spread_mult: float = 1.0
    session_start_utc_hm: tuple[int, int] | None = None
    session_end_utc_hm: tuple[int, int] | None = None


# Exact 12-symbol Research OS universe (BTCUSD dropped per specification).
SYMBOL_SPECS: dict[str, SymbolSpec] = {
    "EURUSD": SymbolSpec("EURUSD", "fx_major", 0.0001, 0.00010, rollover_spread_mult=3.0),
    "GBPUSD": SymbolSpec("GBPUSD", "fx_major", 0.0001, 0.00012, rollover_spread_mult=3.0),
    "AUDUSD": SymbolSpec("AUDUSD", "fx_major", 0.0001, 0.00012, rollover_spread_mult=3.0),
    "NZDUSD": SymbolSpec("NZDUSD", "fx_major", 0.0001, 0.00015, rollover_spread_mult=3.0),
    "USDJPY": SymbolSpec("USDJPY", "fx_major", 0.01, 0.012, rollover_spread_mult=3.0),
    "USDCHF": SymbolSpec("USDCHF", "fx_major", 0.0001, 0.00014, rollover_spread_mult=3.0),
    "XAUUSD": SymbolSpec("XAUUSD", "gold", None, 0.25, rollover_spread_mult=2.5),
    "XTIUSD": SymbolSpec("XTIUSD", "oil", None, 0.03, rollover_spread_mult=2.5),
    "US100": SymbolSpec("US100", "index", None, 1.5, rollover_spread_mult=2.0, session_start_utc_hm=(14, 30), session_end_utc_hm=(21, 0)),
    "US30": SymbolSpec("US30", "index", None, 2.5, rollover_spread_mult=2.0, session_start_utc_hm=(14, 30), session_end_utc_hm=(21, 0)),
    "US500": SymbolSpec("US500", "index", None, 0.5, rollover_spread_mult=2.0, session_start_utc_hm=(14, 30), session_end_utc_hm=(21, 0)),
    "GER40": SymbolSpec("GER40", "index", None, 1.5, rollover_spread_mult=2.0, session_start_utc_hm=(7, 0), session_end_utc_hm=(16, 30)),
}
RESEARCH_SYMBOLS: tuple[str, ...] = tuple(SYMBOL_SPECS.keys())
FX_USD_GROUP: frozenset[str] = frozenset(sym for sym, sp in SYMBOL_SPECS.items() if sp.asset_class == "fx_major")


@dataclass(frozen=True)
class SRGateConfig:
    swing_left: int = 2
    swing_right: int = 2
    zone_atr_mult: float = 0.5
    ema_fast: int = 20
    ema_slow: int = 50
    atr_period: int = 14
    slope_lookback: int = 5
    slope_threshold: float = 0.05
    pin_wick_fraction: float = 0.50
    stop_buffer_atr_mult: float = 0.1
    min_stop_atr_mult: float = 1.0
    exit_model: ExitModel = "single_3r"
    partial_tp1_r: float = 1.5
    target_r: float = 3.0
    tp1_pips: float = 50.0
    tp2_pips: float = 100.0
    commission_bps_per_side: float = 0.35
    rollover_hour_utc: int = 21
    rollover_spread_hours: int = 2
    max_hold_hours: int = 48
    enforce_session_filter: bool = False
    excluded_dates: frozenset[str] = frozenset()  # e.g. XTIUSD futures roll dates (YYYY-MM-DD)
    max_active_zones_per_side: int = 20
    dedupe_atr_h1_mult: float = 0.5
    min_oos_trades: int = 30
    min_profit_factor: float = 1.2
    wf_train_bars: int | None = None
    wf_test_bars: int | None = None
    wf_folds: int = 3

    def __post_init__(self) -> None:
        if self.swing_left < 1 or self.swing_right < 1:
            raise ValueError("swing_left and swing_right must be >= 1")
        if self.slope_threshold <= 0:
            raise ValueError("slope_threshold must be > 0 to avoid dead-market chop")
        if not (0 < self.pin_wick_fraction < 1):
            raise ValueError("pin_wick_fraction must be in (0, 1)")
        if self.min_stop_atr_mult <= 0 or self.zone_atr_mult <= 0:
            raise ValueError("zone_atr_mult and min_stop_atr_mult must be > 0")
        if self.target_r <= 0 or self.partial_tp1_r <= 0 or self.partial_tp1_r >= self.target_r:
            raise ValueError("Require 0 < partial_tp1_r < target_r")
        if self.commission_bps_per_side < 0:
            raise ValueError("commission_bps_per_side must be >= 0")


@dataclass(frozen=True)
class _TimedBar:
    open_ts: datetime
    close_ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    spread: float


@dataclass(frozen=True)
class _SRZone:
    side: Literal["resistance", "support"]
    tf: Literal["H1", "H4"]
    top: float
    bottom: float
    activated_ts: datetime


@dataclass(frozen=True)
class GateTrade:
    symbol: str
    side: Literal["buy", "sell"]
    zone_tf: Literal["H1", "H4"]
    entry_ts: datetime
    exit_ts: datetime
    entry_price: float
    initial_stop: float
    initial_r_price: float
    net_r: float
    exit_reason: str
    tp1_hit: bool
    rollovers_charged: int


def _parse_utc(raw: str) -> datetime:
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _to_timed_bars(bars: list[OHLCBar], minutes: int = 15) -> list[_TimedBar]:
    delta = timedelta(minutes=minutes)
    out: list[_TimedBar] = []
    for b in bars:
        open_ts = _parse_utc(b.timestamp)
        out.append(_TimedBar(open_ts, open_ts + delta, b.open, b.high, b.low, b.close, b.volume, b.spread))
    for i in range(1, len(out)):
        if out[i].open_ts <= out[i - 1].open_ts:
            raise ValueError(f"M15 timestamps must be strictly increasing ({out[i].open_ts} <= {out[i - 1].open_ts})")
    return out


def aggregate_bars(m15_bars: list[_TimedBar], hours: int) -> list[_TimedBar]:
    """Bucket M15 bars strictly into UTC ``hours``-wide bars (``close_ts = bucket_start + hours``)."""
    buckets: list[_TimedBar] = []
    cur_key: datetime | None = None
    cur_o = cur_h = cur_l = cur_c = cur_v = cur_s = 0.0
    span = timedelta(hours=hours)
    for b in m15_bars:
        floor_hour = (b.open_ts.hour // hours) * hours
        key = b.open_ts.replace(hour=floor_hour, minute=0, second=0, microsecond=0)
        if cur_key is None or key != cur_key:
            if cur_key is not None:
                buckets.append(_TimedBar(cur_key, cur_key + span, cur_o, cur_h, cur_l, cur_c, cur_v, cur_s))
            cur_key = key
            cur_o, cur_h, cur_l, cur_c, cur_v, cur_s = b.open, b.high, b.low, b.close, b.volume, b.spread
        else:
            cur_h = max(cur_h, b.high)
            cur_l = min(cur_l, b.low)
            cur_c = b.close
            cur_v += b.volume
            cur_s = b.spread
    if cur_key is not None:
        buckets.append(_TimedBar(cur_key, cur_key + span, cur_o, cur_h, cur_l, cur_c, cur_v, cur_s))
    return buckets


def _ema_series(closes: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if len(closes) < period:
        return out
    alpha = 2.0 / (period + 1.0)
    seed = sum(closes[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(closes)):
        prev = closes[i] * alpha + prev * (1.0 - alpha)
        out[i] = prev
    return out


def _atr_series(bars: list[_TimedBar], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(bars)
    if len(bars) < period:
        return out
    trs: list[float] = []
    for i, b in enumerate(bars):
        if i == 0:
            tr = b.high - b.low
        else:
            pc = bars[i - 1].close
            tr = max(b.high - b.low, abs(b.high - pc), abs(b.low - pc))
        trs.append(tr)
        if i == period - 1:
            out[i] = sum(trs) / period
        elif i >= period:
            prev = out[i - 1]
            assert prev is not None
            out[i] = (prev * (period - 1) + tr) / period
    return out


def compute_htf_trend_series(bars: list[_TimedBar], cfg: SRGateConfig) -> list[TrendState]:
    """Return causal 20/50 EMA + ATR-normalized 5-bar EMA20 slope trend per HTF bar."""
    closes = [b.close for b in bars]
    ema_fast = _ema_series(closes, cfg.ema_fast)
    ema_slow = _ema_series(closes, cfg.ema_slow)
    atr = _atr_series(bars, cfg.atr_period)
    out: list[TrendState] = ["flat"] * len(bars)
    lb = cfg.slope_lookback
    for i, b in enumerate(bars):
        ef = ema_fast[i]
        es = ema_slow[i]
        ef_prev = ema_fast[i - lb] if i >= lb else None
        cur_atr = atr[i]
        if ef is None or es is None or ef_prev is None or cur_atr is None or cur_atr <= 0:
            continue
        slope_norm = (ef - ef_prev) / cur_atr
        if b.close < ef < es and slope_norm < -cfg.slope_threshold:
            out[i] = "down"
        elif b.close > ef > es and slope_norm > cfg.slope_threshold:
            out[i] = "up"
    return out


def build_confirmed_htf_zones(
    htf_bars: list[_TimedBar],
    tf: Literal["H1", "H4"],
    cfg: SRGateConfig,
) -> list[_SRZone]:
    """Return swing zones sorted by ``activated_ts`` (strictly ``htf_bars[T + swing_right].close_ts``)."""
    atr = _atr_series(htf_bars, cfg.atr_period)
    left = cfg.swing_left
    right = cfg.swing_right
    zones: list[_SRZone] = []
    for act_idx in range(left + right, len(htf_bars)):
        center = act_idx - right
        cur_atr = atr[act_idx]
        if cur_atr is None or cur_atr <= 0:
            continue
        c_hi = htf_bars[center].high
        c_lo = htf_bars[center].low
        is_sh = all(htf_bars[k].high < c_hi for k in range(center - left, center)) and all(
            htf_bars[k].high <= c_hi for k in range(center + 1, act_idx + 1)
        )
        is_sl = all(htf_bars[k].low > c_lo for k in range(center - left, center)) and all(
            htf_bars[k].low >= c_lo for k in range(center + 1, act_idx + 1)
        )
        act_ts = htf_bars[act_idx].close_ts
        band = cfg.zone_atr_mult * cur_atr
        if is_sh:
            zones.append(_SRZone("resistance", tf, top=c_hi, bottom=max(0.0, c_hi - band), activated_ts=act_ts))
        if is_sl:
            zones.append(_SRZone("support", tf, top=c_lo + band, bottom=c_lo, activated_ts=act_ts))
    zones.sort(key=lambda z: z.activated_ts)
    return zones


def _effective_spread(bar: _TimedBar, spec: SymbolSpec, cfg: SRGateConfig, cost_mult: float) -> float:
    base = bar.spread if bar.spread > 0 else spec.default_spread_price
    end_hr = cfg.rollover_hour_utc + cfg.rollover_spread_hours
    in_rollover = (cfg.rollover_hour_utc <= bar.open_ts.hour < end_hr) or (
        end_hr > 24 and bar.open_ts.hour < (end_hr - 24)
    )
    mult = spec.rollover_spread_mult if in_rollover else 1.0
    return base * mult * cost_mult


def _in_session(ts: datetime, spec: SymbolSpec, cfg: SRGateConfig) -> bool:
    if not cfg.enforce_session_filter or spec.session_start_utc_hm is None or spec.session_end_utc_hm is None:
        return True
    hm = (ts.hour, ts.minute)
    return spec.session_start_utc_hm <= hm <= spec.session_end_utc_hm


def _rollover_count_crossed(prev_ts: datetime, cur_ts: datetime, rollover_hour_utc: int) -> int:
    """Return swap-unit count (3 on Wednesday rollover, 1 other weekdays, 0 if no rollover crossed)."""
    if cur_ts <= prev_ts:
        return 0
    units = 0
    day = prev_ts.date()
    end_day = cur_ts.date()
    while day <= end_day:
        marker = datetime(day.year, day.month, day.day, rollover_hour_utc, 0, tzinfo=timezone.utc)
        if prev_ts < marker <= cur_ts:
            weekday = marker.weekday()  # Mon=0 .. Wed=2 .. Sun=6
            if weekday == 2:
                units += 3
            elif weekday < 5:
                units += 1
        day += timedelta(days=1)
    return units


def _is_rejection_candle(bar: _TimedBar, prev: _TimedBar, zone: _SRZone, pin_frac: float) -> bool:
    rng = bar.high - bar.low
    if rng <= 0:
        return False
    if zone.side == "resistance":
        if not (bar.high >= zone.bottom and bar.close < zone.bottom):
            return False
        upper_wick = bar.high - max(bar.open, bar.close)
        pin = upper_wick >= pin_frac * rng
        engulf = bar.close < bar.open and bar.open >= prev.close and bar.close <= prev.open
        return pin or engulf
    if not (bar.low <= zone.top and bar.close > zone.top):
        return False
    lower_wick = min(bar.open, bar.close) - bar.low
    pin = lower_wick >= pin_frac * rng
    engulf = bar.close > bar.open and bar.open <= prev.close and bar.close >= prev.open
    return pin or engulf


def _dedupe_zone(zones: list[_SRZone], cand: _SRZone, min_gap: float, max_per_side: int) -> None:
    mid = 0.5 * (cand.top + cand.bottom)
    for existing in zones:
        if existing.side == cand.side and abs(0.5 * (existing.top + existing.bottom) - mid) < min_gap:
            return
    zones.append(cand)
    same = [z for z in zones if z.side == cand.side]
    if len(same) > max_per_side:
        oldest = same[0]
        zones.remove(oldest)


def _simulate_sr_gate(
    m15_bars: list[_TimedBar],
    spec: SymbolSpec,
    cfg: SRGateConfig,
    *,
    cost_mult: float = 1.0,
) -> tuple[list[GateTrade], int]:
    """Run causal M15 rejection gate simulation across ``m15_bars`` returning ``(trades, skipped_inverted_rr)``."""
    h1_bars = aggregate_bars(m15_bars, 1)
    h4_bars = aggregate_bars(m15_bars, 4)
    h1_trends = compute_htf_trend_series(h1_bars, cfg)
    h4_trends = compute_htf_trend_series(h4_bars, cfg)
    h1_atr = _atr_series(h1_bars, cfg.atr_period)
    m15_atr = _atr_series(m15_bars, cfg.atr_period)
    pending_zones = sorted(
        build_confirmed_htf_zones(h1_bars, "H1", cfg) + build_confirmed_htf_zones(h4_bars, "H4", cfg),
        key=lambda z: z.activated_ts,
    )

    h1_ptr = -1
    h4_ptr = -1
    zone_ptr = 0
    active_zones: list[_SRZone] = []
    trades: list[GateTrade] = []
    skipped_inverted = 0

    comm_rate = cfg.commission_bps_per_side * cost_mult / 10_000.0
    max_hold_td = timedelta(hours=cfg.max_hold_hours)

    # Open position state
    pending_entry: tuple[Literal["buy", "sell"], _SRZone, float] | None = None  # (side, zone, atr_m15)
    in_pos = False
    pos_side: Literal["buy", "sell"] = "buy"
    pos_zone_tf: Literal["H1", "H4"] = "H1"
    entry_ts = m15_bars[0].open_ts
    prev_bar_ts = m15_bars[0].open_ts
    entry_price = 0.0
    init_stop = 0.0
    cur_stop = 0.0
    init_r = 0.0
    tp1_price: float | None = None
    tp2_price = 0.0
    tp1_r = 0.0
    tp2_r = 0.0
    tp1_hit = False
    realized_r = 0.0
    remaining = 1.0
    rollovers = 0
    swap_price_accum = 0.0

    def _finalize(exit_ts: datetime, exit_price: float, reason: str, cur_spread: float) -> None:
        nonlocal in_pos
        pnl_leg = (exit_price - entry_price) if pos_side == "buy" else (entry_price - exit_price)
        exit_comm = exit_price * comm_rate
        leg_r = ((pnl_leg - exit_comm) / init_r) * remaining
        entry_comm_r = (entry_price * comm_rate) / init_r
        swap_r = swap_price_accum / init_r
        net_r = realized_r + leg_r - entry_comm_r - swap_r
        trades.append(
            GateTrade(
                symbol=spec.symbol,
                side=pos_side,
                zone_tf=pos_zone_tf,
                entry_ts=entry_ts,
                exit_ts=exit_ts,
                entry_price=entry_price,
                initial_stop=init_stop,
                initial_r_price=init_r,
                net_r=net_r,
                exit_reason=reason,
                tp1_hit=tp1_hit,
                rollovers_charged=rollovers,
            )
        )
        in_pos = False

    for i, bar in enumerate(m15_bars):
        spread = _effective_spread(bar, spec, cfg, cost_mult)
        # Advance closed HTF pointers strictly where close_ts <= bar.open_ts for entries, updated to bar.close_ts for signals.
        while zone_ptr < len(pending_zones) and pending_zones[zone_ptr].activated_ts <= bar.open_ts:
            z = pending_zones[zone_ptr]
            h1_gap = (h1_atr[h1_ptr] or 0.0) * cfg.dedupe_atr_h1_mult if h1_ptr >= 0 else 0.0
            _dedupe_zone(active_zones, z, h1_gap, cfg.max_active_zones_per_side)
            zone_ptr += 1

        # 1. Execute signal generated on closed bar i-1 strictly at bar i OPEN (Bid/Ask aware).
        if not in_pos and pending_entry is not None:
            sig_side, sig_zone, sig_atr_m15 = pending_entry
            pending_entry = None
            if bar.open_ts.strftime("%Y-%m-%d") not in cfg.excluded_dates and _in_session(bar.open_ts, spec, cfg):
                fill = (bar.open + spread) if sig_side == "buy" else bar.open
                if sig_side == "buy":
                    raw_stop = sig_zone.bottom - cfg.stop_buffer_atr_mult * sig_atr_m15
                    dist = max(fill - raw_stop, cfg.min_stop_atr_mult * sig_atr_m15)
                    stop_px = fill - dist
                else:
                    raw_stop = sig_zone.top + cfg.stop_buffer_atr_mult * sig_atr_m15
                    dist = max(raw_stop - fill, cfg.min_stop_atr_mult * sig_atr_m15)
                    stop_px = fill + dist

                valid_entry = dist > 0 and stop_px > 0
                if valid_entry and cfg.exit_model == "partial_50_100_pips":
                    assert spec.pip_size is not None
                    tp1_dist = cfg.tp1_pips * spec.pip_size
                    tp2_dist = cfg.tp2_pips * spec.pip_size
                    if tp1_dist < dist:
                        skipped_inverted += 1
                        valid_entry = False
                    else:
                        tp1_r = tp1_dist / dist
                        tp2_r = tp2_dist / dist
                        tp1_price = (fill + tp1_dist) if sig_side == "buy" else (fill - tp1_dist)
                        tp2_price = (fill + tp2_dist) if sig_side == "buy" else (fill - tp2_dist)
                elif valid_entry and cfg.exit_model == "partial_be_r":
                    tp1_r = cfg.partial_tp1_r
                    tp2_r = cfg.target_r
                    tp1_price = (fill + dist * tp1_r) if sig_side == "buy" else (fill - dist * tp1_r)
                    tp2_price = (fill + dist * tp2_r) if sig_side == "buy" else (fill - dist * tp2_r)
                elif valid_entry:
                    tp1_price = None
                    tp1_r = 0.0
                    tp2_r = cfg.target_r
                    tp2_price = (fill + dist * tp2_r) if sig_side == "buy" else (fill - dist * tp2_r)

                if valid_entry:
                    in_pos = True
                    pos_side = sig_side
                    pos_zone_tf = sig_zone.tf
                    entry_ts = bar.open_ts
                    prev_bar_ts = bar.open_ts
                    entry_price = fill
                    init_stop = stop_px
                    cur_stop = stop_px
                    init_r = dist
                    tp1_hit = False
                    realized_r = 0.0
                    remaining = 1.0
                    rollovers = 0
                    swap_price_accum = 0.0

        # 2. Manage active trade conservatively (Bid for long exits; Ask = Bid + spread for short exits).
        if in_pos:
            sw_units = _rollover_count_crossed(prev_bar_ts, bar.close_ts, cfg.rollover_hour_utc)
            if sw_units > 0:
                rollovers += sw_units
                per_day = spec.swap_long_price_per_day if pos_side == "buy" else spec.swap_short_price_per_day
                swap_price_accum += sw_units * per_day * cost_mult
            prev_bar_ts = bar.close_ts

            def _hit_sl(sl_px: float) -> bool:
                return (bar.low <= sl_px) if pos_side == "buy" else (bar.high + spread >= sl_px)

            def _hit_tp(tp_px: float) -> bool:
                return (bar.high >= tp_px) if pos_side == "buy" else (bar.low + spread <= tp_px)

            if not tp1_hit:
                sl_now = _hit_sl(cur_stop)
                if tp1_price is not None:
                    tp1_now = _hit_tp(tp1_price)
                    if sl_now:
                        _finalize(bar.close_ts, cur_stop, "stop_loss", spread)
                    elif tp1_now:
                        # Lock 50% at TP1 and move stop to cost-adjusted breakeven.
                        tp1_exit_comm = tp1_price * comm_rate
                        realized_r += 0.5 * (((tp1_price - entry_price) if pos_side == "buy" else (entry_price - tp1_price)) - tp1_exit_comm) / init_r
                        remaining = 0.5
                        tp1_hit = True
                        be_offset = entry_price * comm_rate * 2.0
                        cur_stop = (entry_price + be_offset) if pos_side == "buy" else (entry_price - be_offset)
                        # Same-bar pessimistic reversal back to BE after TP1 hit.
                        if _hit_sl(cur_stop):
                            _finalize(bar.close_ts, cur_stop, "tp1_then_be_same_bar", spread)
                        elif _hit_tp(tp2_price):
                            _finalize(bar.close_ts, tp2_price, "tp1_and_tp2_same_bar", spread)
                else:
                    if sl_now:
                        _finalize(bar.close_ts, cur_stop, "stop_loss", spread)
                    elif _hit_tp(tp2_price):
                        _finalize(bar.close_ts, tp2_price, "take_profit_3r", spread)
            else:
                if _hit_sl(cur_stop):
                    _finalize(bar.close_ts, cur_stop, "tp1_then_breakeven", spread)
                elif _hit_tp(tp2_price):
                    _finalize(bar.close_ts, tp2_price, "tp1_and_tp2", spread)

            if in_pos and (
                (bar.close_ts - entry_ts) >= max_hold_td
                or bar.open_ts.strftime("%Y-%m-%d") in cfg.excluded_dates
            ):
                timeout_px = bar.close if pos_side == "buy" else (bar.close + spread)
                _finalize(bar.close_ts, timeout_px, "timeout_or_roll_exit", spread)

        # 3. Advance closed HTF pointers through bar.close_ts (NEVER reading unclosed H1/H4 bars!).
        while h1_ptr + 1 < len(h1_bars) and h1_bars[h1_ptr + 1].close_ts <= bar.close_ts:
            h1_ptr += 1
        while h4_ptr + 1 < len(h4_bars) and h4_bars[h4_ptr + 1].close_ts <= bar.close_ts:
            h4_ptr += 1

        # 4. Pierced-zone invalidation on closed M15 bar i BEFORE checking rejection.
        surviving: list[_SRZone] = []
        for z in active_zones:
            if z.side == "resistance" and bar.close > z.top:
                continue
            if z.side == "support" and bar.close < z.bottom:
                continue
            surviving.append(z)
        active_zones = surviving

        # 5. Evaluate mechanical M15 rejection gate for execution at bar i+1 open.
        if (
            not in_pos
            and pending_entry is None
            and i > 0
            and i < len(m15_bars) - 1
            and h1_ptr >= 0
            and h4_ptr >= 0
            and m15_atr[i] is not None
            and m15_atr[i] > 0
            and bar.open_ts.strftime("%Y-%m-%d") not in cfg.excluded_dates
            and _in_session(bar.open_ts, spec, cfg)
        ):
            h1_t = h1_trends[h1_ptr]
            h4_t = h4_trends[h4_ptr]
            if h1_t == h4_t and h1_t in ("up", "down"):
                wanted_zone: Literal["resistance", "support"] = "resistance" if h1_t == "down" else "support"
                sig_side_new: Literal["buy", "sell"] = "sell" if h1_t == "down" else "buy"
                for z in reversed(active_zones):
                    if z.side == wanted_zone and _is_rejection_candle(bar, m15_bars[i - 1], z, cfg.pin_wick_fraction):
                        pending_entry = (sig_side_new, z, float(m15_atr[i]))  # type: ignore[arg-type]
                        break

        # 6. Activate any new zones confirmed strictly by bar.close_ts (ready from bar i+1 onward).
        while zone_ptr < len(pending_zones) and pending_zones[zone_ptr].activated_ts <= bar.close_ts:
            z = pending_zones[zone_ptr]
            h1_gap = (h1_atr[h1_ptr] or 0.0) * cfg.dedupe_atr_h1_mult if h1_ptr >= 0 else 0.0
            _dedupe_zone(active_zones, z, h1_gap, cfg.max_active_zones_per_side)
            zone_ptr += 1

    return trades, skipped_inverted


def _trade_metrics(trades: list[GateTrade]) -> dict:
    if not trades:
        return {"trades": 0, "totalR": 0.0, "winRatePct": 0.0, "profitFactor": 0.0, "expectancyR": 0.0, "maxDrawdownR": 0.0}
    total_r = sum(t.net_r for t in trades)
    gross_win = sum(t.net_r for t in trades if t.net_r > 0)
    gross_loss = abs(sum(t.net_r for t in trades if t.net_r < 0))
    win_rate = sum(1 for t in trades if t.net_r > 0) / len(trades) * 100.0
    pf = (gross_win / gross_loss) if gross_loss > 0 else (math.inf if gross_win > 0 else 0.0)
    cum = peak = max_dd = 0.0
    for t in trades:
        cum += t.net_r
        peak = max(peak, cum)
        max_dd = min(max_dd, cum - peak)
    return {
        "trades": len(trades),
        "totalR": round(total_r, 3),
        "winRatePct": round(win_rate, 1),
        "profitFactor": round(pf, 2) if math.isfinite(pf) else "inf",
        "expectancyR": round(total_r / len(trades), 3),
        "maxDrawdownR": round(max_dd, 3),
    }


def _walk_forward_slices(total_bars: int, cfg: SRGateConfig) -> list[tuple[int, int, int]]:
    """Return rolling ``(train_start, test_start, test_end)`` windows."""
    if cfg.wf_train_bars and cfg.wf_test_bars:
        out: list[tuple[int, int, int]] = []
        tr_start = 0
        while tr_start + cfg.wf_train_bars + cfg.wf_test_bars <= total_bars:
            te_start = tr_start + cfg.wf_train_bars
            te_end = te_start + cfg.wf_test_bars
            out.append((tr_start, te_start, te_end))
            tr_start += cfg.wf_test_bars
        return out
    # Default: N equal rolling unseen folds covering the final 60% of the series.
    folds = max(1, cfg.wf_folds)
    train_len = int(total_bars * 0.40)
    rem = total_bars - train_len
    step = max(1, rem // folds)
    slices: list[tuple[int, int, int]] = []
    for k in range(folds):
        te_start = train_len + k * step
        te_end = total_bars if k == folds - 1 else min(total_bars, te_start + step)
        if te_end > te_start:
            slices.append((te_start - train_len, te_start, te_end))
    return slices


def run_sr_gate_symbol(symbol: str, m15_bars: list[OHLCBar], config: SRGateConfig | None = None) -> dict:
    """Evaluate the hardened M15/H1/H4 S/R Rejection Gate for one of the 12 Research OS symbols."""
    sym = symbol.strip().upper()
    if sym not in SYMBOL_SPECS:
        raise ValueError(f"Unsupported symbol {sym!r}; allowed 12 symbols: {', '.join(RESEARCH_SYMBOLS)}")
    cfg = config or SRGateConfig()
    spec = SYMBOL_SPECS[sym]

    if cfg.exit_model == "partial_50_100_pips" and spec.pip_size is None:
        return {
            "researchOnly": True,
            "symbol": sym,
            "assetClass": spec.asset_class,
            "exitModel": cfg.exit_model,
            "skipped": True,
            "reason": f"Fixed 50/100-pip exit is restricted to FX majors; use single_3r or partial_be_r for {sym}",
            "passed": False,
        }

    timed = _to_timed_bars(m15_bars, minutes=15)
    if len(timed) < 200:
        raise ValueError(f"Need at least 200 M15 bars for H4 EMA50 warmup + walk-forward (got {len(timed)})")

    slices = _walk_forward_slices(len(timed), cfg)
    if not slices:
        raise ValueError("Series too short for requested walk-forward train/test window sizes")

    trades_1x, skipped_inv = _simulate_sr_gate(timed, spec, cfg, cost_mult=1.0)
    trades_2x, _ = _simulate_sr_gate(timed, spec, cfg, cost_mult=2.0)

    # Aggregate strictly unseen walk-forward test windows (no trade double-counted across folds).
    oos_1x: list[GateTrade] = []
    oos_2x: list[GateTrade] = []
    fold_summaries: list[dict] = []
    for fold_idx, (tr_s, te_s, te_e) in enumerate(slices, start=1):
        t_start = timed[te_s].open_ts
        t_end = timed[te_e - 1].close_ts
        f1 = [t for t in trades_1x if t_start <= t.entry_ts < t_end]
        f2 = [t for t in trades_2x if t_start <= t.entry_ts < t_end]
        oos_1x.extend(f1)
        oos_2x.extend(f2)
        fold_summaries.append({
            "fold": fold_idx,
            "trainStart": timed[tr_s].open_ts.isoformat(),
            "testStart": t_start.isoformat(),
            "testEnd": t_end.isoformat(),
            "test1x": _trade_metrics(f1),
            "test2x": _trade_metrics(f2),
        })

    m1 = _trade_metrics(oos_1x)
    m2 = _trade_metrics(oos_2x)
    pf_val = float("inf") if m1["profitFactor"] == "inf" else float(m1["profitFactor"])
    checks = [
        {"label": f"OOS episodes >= {cfg.min_oos_trades}", "passed": m1["trades"] >= cfg.min_oos_trades, "value": str(m1["trades"])},
        {"label": f"OOS profit factor > {cfg.min_profit_factor:.2f}", "passed": pf_val > cfg.min_profit_factor, "value": str(m1["profitFactor"])},
        {"label": "OOS total R > 0 at 2x costs", "passed": m2["totalR"] > 0.0, "value": f"{m2['totalR']:.3f}R"},
    ]
    return {
        "researchOnly": True,
        "symbol": sym,
        "assetClass": spec.asset_class,
        "exitModel": cfg.exit_model,
        "skipped": False,
        "barsM15": len(timed),
        "shortHistoryWarning": len(timed) < 96 * 120,  # ~6 trading months of M15 bars
        "skippedInvertedRR": skipped_inv,
        "oos1x": m1,
        "oos2x": m2,
        "folds": fold_summaries,
        "checks": checks,
        "passed": all(c["passed"] for c in checks),
        "oosTrades1x": oos_1x,
    }


def compute_concurrent_exposure(trades_by_symbol: dict[str, list[GateTrade]]) -> dict:
    """Measure peak concurrent open episodes across symbols and within the correlated USD FX group."""
    events: list[tuple[datetime, int, str]] = []
    for sym, tlist in trades_by_symbol.items():
        for tr in tlist:
            events.append((tr.entry_ts, 1, sym))
            events.append((tr.exit_ts, -1, sym))
    # Process exits (-1) before entries (+1) at identical timestamps.
    events.sort(key=lambda item: (item[0], item[1]))
    open_syms: dict[str, int] = {}
    max_total = 0
    max_fx = 0
    for _ts, delta, sym in events:
        if delta > 0:
            open_syms[sym] = open_syms.get(sym, 0) + 1
        else:
            cnt = open_syms.get(sym, 0) - 1
            if cnt <= 0:
                open_syms.pop(sym, None)
            else:
                open_syms[sym] = cnt
        cur_total = sum(open_syms.values())
        cur_fx = sum(cnt for s, cnt in open_syms.items() if s in FX_USD_GROUP)
        max_total = max(max_total, cur_total)
        max_fx = max(max_fx, cur_fx)
    return {
        "maxConcurrentPositions": max_total,
        "maxConcurrentFxUsdGroup": max_fx,
        "symbolsAnalyzed": sorted(trades_by_symbol.keys()),
    }
