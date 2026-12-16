"""Causal, research-only market-structure detectors (Support/Resistance channels & Order Blocks).

Ports the core ideas from two public TradingView Pine scripts while fixing their backtest and
correctness defects:

- **S/R Channels** (from LonesomeTheBlue Pine v6):
  - Strictly causal (no ``extend.both`` backward redraw; pivots register only at ``pivot_idx + prd``).
  - Fixed engulfing touch test: ``low <= hi and high >= lo`` (counts candles spanning the zone).
  - ATR-normalized channel width instead of 300-bar ``highest - lowest`` percentage (prevents a
    single news spike from merging unrelated levels for 300 bars).
- **Order Blocks** (from Flux Charts Pine v5):
  - Drops fabricated directional breakout-bar volume splits (tracks only ``origin_tick_volume``).
  - Fixes inverted bullish OB initial bounds (``min``/``max``) and the adjacent-swing reverse-loop
    bug that pulled breakout bar ``t`` into the origin zone.
  - Removes the ``maxDistanceToLastBar = 1750`` cutoff so replays match live deterministically.
  - ``combine_overlapping_obs`` merges only zones with matching ``ob_type`` AND ``is_breaker``
    state (never lets a broken zone silently mark an active zone as broken).

Strictly research-only: never imported by broker adapters, ``fx_risk.py``, or ``abutron_risk_core``.
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

PivotSource = Literal["high_low", "close_open"]
OBEndMethod = Literal["wick", "close"]
OBType = Literal["bull", "bear"]


@dataclass(frozen=True)
class OHLCBar:
    """Single OHLC bar with optional tick volume and spread (in price units)."""

    timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    spread: float = 0.0

    def __post_init__(self) -> None:
        for name in ("open", "high", "low", "close"):
            val = float(getattr(self, name))
            if not math.isfinite(val) or val <= 0:
                raise ValueError(f"OHLCBar.{name} must be finite and > 0 (got {val!r} at {self.timestamp})")
        if self.high < max(self.open, self.close):
            raise ValueError(f"OHLCBar.high ({self.high}) < max(open, close) at {self.timestamp}")
        if self.low > min(self.open, self.close):
            raise ValueError(f"OHLCBar.low ({self.low}) > min(open, close) at {self.timestamp}")
        if not math.isfinite(self.volume) or self.volume < 0:
            raise ValueError(f"OHLCBar.volume must be finite and >= 0 (got {self.volume!r})")
        if not math.isfinite(self.spread) or self.spread < 0:
            raise ValueError(f"OHLCBar.spread must be finite and >= 0 (got {self.spread!r})")


def _find_col(headers: list[str], candidates: tuple[str, ...]) -> str | None:
    lowered = {h.strip().lower(): h for h in headers}
    for cand in candidates:
        if cand in lowered:
            return lowered[cand]
    return None


def load_ohlc_csv(path: str | Path) -> list[OHLCBar]:
    """Load OHLC bars from an MT5/TradingView/generic CSV file with strict validation."""
    csv_path = Path(path)
    if not csv_path.is_file():
        raise FileNotFoundError(f"OHLC CSV file not found: {csv_path}")
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"OHLC CSV has no header row: {csv_path}")
        ts_col = _find_col(reader.fieldnames, ("timestamp", "time", "date", "datetime"))
        o_col = _find_col(reader.fieldnames, ("open",))
        h_col = _find_col(reader.fieldnames, ("high",))
        l_col = _find_col(reader.fieldnames, ("low",))
        c_col = _find_col(reader.fieldnames, ("close",))
        v_col = _find_col(reader.fieldnames, ("volume", "tick_volume", "tickvol", "vol"))
        s_col = _find_col(reader.fieldnames, ("spread", "spread_price"))
        missing = [name for name, col in (("timestamp/time/date", ts_col), ("open", o_col), ("high", h_col), ("low", l_col), ("close", c_col)) if col is None]
        if missing:
            raise ValueError(f"OHLC CSV missing required columns: {', '.join(missing)}")

        bars: list[OHLCBar] = []
        assert ts_col and o_col and h_col and l_col and c_col
        for line_no, row in enumerate(reader, start=2):
            ts = (row.get(ts_col) or "").strip()
            if not ts:
                raise ValueError(f"Row {line_no}: empty timestamp")
            try:
                bar = OHLCBar(
                    timestamp=ts,
                    open=float(row[o_col]),
                    high=float(row[h_col]),
                    low=float(row[l_col]),
                    close=float(row[c_col]),
                    volume=float(row[v_col]) if v_col and (row.get(v_col) or "").strip() else 0.0,
                    spread=float(row[s_col]) if s_col and (row.get(s_col) or "").strip() else 0.0,
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Row {line_no}: invalid OHLC value ({exc})") from exc
            if bars and bar.timestamp <= bars[-1].timestamp:
                raise ValueError(f"Row {line_no}: timestamps must be strictly increasing ({bar.timestamp!r} <= {bars[-1].timestamp!r})")
            bars.append(bar)
    if not bars:
        raise ValueError(f"OHLC CSV contains zero data rows: {csv_path}")
    return bars


def wilder_atr(bars: list[OHLCBar], period: int = 10) -> list[float | None]:
    """Return a strictly causal Wilder's ATR series (``None`` until ``period`` true ranges exist)."""
    if period < 1:
        raise ValueError("ATR period must be >= 1")
    out: list[float | None] = [None] * len(bars)
    if len(bars) < period:
        return out
    true_ranges: list[float] = []
    for idx, bar in enumerate(bars):
        if idx == 0:
            tr = bar.high - bar.low
        else:
            prev_close = bars[idx - 1].close
            tr = max(bar.high - bar.low, abs(bar.high - prev_close), abs(bar.low - prev_close))
        true_ranges.append(tr)
        if idx == period - 1:
            out[idx] = sum(true_ranges) / period
        elif idx >= period:
            prev_atr = out[idx - 1]
            assert prev_atr is not None
            out[idx] = (prev_atr * (period - 1) + tr) / period
    return out


# ---------------------------------------------------------------------------
# Causal ATR-normalized Support / Resistance Channels
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SRChannel:
    high: float
    low: float
    pivot_count: int
    touches: int
    strength: int
    confirmed_bar_index: int


@dataclass(frozen=True)
class SRBarSnapshot:
    bar_index: int
    timestamp: str
    atr: float | None
    channels: tuple[SRChannel, ...]
    resistance_broken: bool
    support_broken: bool
    broken_channel: SRChannel | None


@dataclass(frozen=True)
class SRChannelConfig:
    pivot_period: int = 10
    source: PivotSource = "high_low"
    atr_period: int = 14
    channel_atr_mult: float = 0.75
    min_pivots: int = 2
    max_channels: int = 6
    loopback: int = 290
    suppress_break_when_in_channel: bool = False

    def __post_init__(self) -> None:
        if self.pivot_period < 2:
            raise ValueError("pivot_period must be >= 2")
        if self.atr_period < 1:
            raise ValueError("atr_period must be >= 1")
        if not math.isfinite(self.channel_atr_mult) or self.channel_atr_mult <= 0:
            raise ValueError("channel_atr_mult must be finite and > 0")
        if self.min_pivots < 1:
            raise ValueError("min_pivots must be >= 1")
        if self.max_channels < 1:
            raise ValueError("max_channels must be >= 1")
        if self.loopback < self.pivot_period * 2:
            raise ValueError("loopback must be >= 2 * pivot_period")


def _cluster_sr_channels(
    bars: list[OHLCBar],
    bar_index: int,
    pivots: list[tuple[int, float]],
    max_width: float,
    cfg: SRChannelConfig,
) -> tuple[SRChannel, ...]:
    candidates: list[tuple[int, int, int, float, float]] = []
    start_idx = max(0, bar_index - cfg.loopback)
    for _, anchor_price in pivots:
        lo = anchor_price
        hi = anchor_price
        pivot_count = 0
        for _, cpp in pivots:
            width = (hi - cpp) if cpp <= hi else (cpp - lo)
            if width <= max_width:
                if cpp <= hi:
                    lo = min(lo, cpp)
                else:
                    hi = max(hi, cpp)
                pivot_count += 1
        if pivot_count < cfg.min_pivots:
            continue
        # Fixed engulfing touch check: any bar whose [low, high] intersects [lo, hi] counts.
        touches = 0
        for y in range(start_idx, bar_index + 1):
            b = bars[y]
            if b.low <= hi and b.high >= lo:
                touches += 1
        strength = pivot_count * 20 + touches
        candidates.append((strength, pivot_count, touches, hi, lo))

    selected: list[SRChannel] = []
    used = [False] * len(candidates)
    for _ in range(cfg.max_channels):
        best_idx = -1
        best_strength = -1
        for idx, (strength, _, _, _, _) in enumerate(candidates):
            if not used[idx] and strength > best_strength:
                best_strength = strength
                best_idx = idx
        if best_idx < 0:
            break
        _, p_cnt, touches, hh, ll = candidates[best_idx]
        selected.append(
            SRChannel(
                high=hh,
                low=ll,
                pivot_count=p_cnt,
                touches=touches,
                strength=best_strength,
                confirmed_bar_index=bar_index,
            )
        )
        # Exclude overlapping candidates (same greedy non-overlap logic as Pine script).
        for idx, (_, _, _, ch, cl) in enumerate(candidates):
            if ch >= ll and cl <= hh:
                used[idx] = True
    selected.sort(key=lambda ch: ch.strength, reverse=True)
    return tuple(selected)


def detect_sr_channels(bars: list[OHLCBar], config: SRChannelConfig | None = None) -> list[SRBarSnapshot]:
    """Compute strictly causal ATR-normalized S/R channel snapshots for every bar."""
    cfg = config or SRChannelConfig()
    atr_series = wilder_atr(bars, cfg.atr_period)
    pivots: list[tuple[int, float]] = []  # newest first: (confirmed_idx, price)
    channels: tuple[SRChannel, ...] = ()
    snapshots: list[SRBarSnapshot] = []
    prd = cfg.pivot_period

    for t, bar in enumerate(bars):
        # Strictly causal pivot confirmation: center = t - prd, confirmed only after prd right bars close.
        new_pivot = False
        if t >= 2 * prd:
            center = t - prd
            left = center - prd
            right = t
            if cfg.source == "high_low":
                c_hi = bars[center].high
                c_lo = bars[center].low
                is_ph = all(bars[k].high < c_hi for k in range(left, center)) and all(bars[k].high <= c_hi for k in range(center + 1, right + 1))
                is_pl = all(bars[k].low > c_lo for k in range(left, center)) and all(bars[k].low >= c_lo for k in range(center + 1, right + 1))
            else:
                c_hi = max(bars[center].open, bars[center].close)
                c_lo = min(bars[center].open, bars[center].close)
                is_ph = all(max(bars[k].open, bars[k].close) < c_hi for k in range(left, center)) and all(
                    max(bars[k].open, bars[k].close) <= c_hi for k in range(center + 1, right + 1)
                )
                is_pl = all(min(bars[k].open, bars[k].close) > c_lo for k in range(left, center)) and all(
                    min(bars[k].open, bars[k].close) >= c_lo for k in range(center + 1, right + 1)
                )
            if is_ph:
                pivots.insert(0, (t, c_hi))
                new_pivot = True
            if is_pl:
                pivots.insert(0, (t, c_lo))
                new_pivot = True
            # Evict pivots older than loopback (relative to current bar t).
            while pivots and (t - pivots[-1][0]) > cfg.loopback:
                pivots.pop()

        cur_atr = atr_series[t]
        if new_pivot and cur_atr is not None and cur_atr > 0:
            max_width = cur_atr * cfg.channel_atr_mult
            channels = _cluster_sr_channels(bars, t, pivots, max_width, cfg)

        res_broken = False
        sup_broken = False
        broken_ch: SRChannel | None = None
        if t > 0 and channels:
            prev_close = bars[t - 1].close
            in_channel = any(ch.low <= bar.close <= ch.high for ch in channels)
            if not (cfg.suppress_break_when_in_channel and in_channel):
                for ch in channels:
                    if prev_close <= ch.high and bar.close > ch.high:
                        res_broken = True
                        broken_ch = ch
                        break
                    if prev_close >= ch.low and bar.close < ch.low:
                        sup_broken = True
                        broken_ch = ch
                        break

        snapshots.append(
            SRBarSnapshot(
                bar_index=t,
                timestamp=bar.timestamp,
                atr=cur_atr,
                channels=channels,
                resistance_broken=res_broken,
                support_broken=sup_broken,
                broken_channel=broken_ch,
            )
        )
    return snapshots


# ---------------------------------------------------------------------------
# Causal ATR-capped Order Blocks (no fake volume split, no 1750-bar cutoff)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OrderBlock:
    ob_type: OBType
    top: float
    bottom: float
    origin_bar_index: int
    origin_timestamp: str
    confirmed_bar_index: int
    origin_tick_volume: float
    is_breaker: bool = False
    break_bar_index: int | None = None
    break_timestamp: str | None = None
    combined: bool = False


@dataclass(frozen=True)
class OBBarSnapshot:
    bar_index: int
    timestamp: str
    atr: float | None
    active_bull_obs: tuple[OrderBlock, ...]
    active_bear_obs: tuple[OrderBlock, ...]
    bull_breakers: tuple[OrderBlock, ...]
    bear_breakers: tuple[OrderBlock, ...]
    new_bull_ob: OrderBlock | None
    new_bear_ob: OrderBlock | None
    new_bull_breaker: OrderBlock | None
    new_bear_breaker: OrderBlock | None
    bull_retest: OrderBlock | None
    bear_retest: OrderBlock | None


@dataclass(frozen=True)
class OrderBlockConfig:
    swing_length: int = 10
    atr_period: int = 10
    max_atr_mult: float = 2.0
    end_method: OBEndMethod = "wick"
    combine_overlapping: bool = True
    require_left_confirmation: bool = True
    max_order_blocks_per_side: int = 30

    def __post_init__(self) -> None:
        if self.swing_length < 2:
            raise ValueError("swing_length must be >= 2")
        if self.atr_period < 1:
            raise ValueError("atr_period must be >= 1")
        if not math.isfinite(self.max_atr_mult) or self.max_atr_mult <= 0:
            raise ValueError("max_atr_mult must be finite and > 0")
        if self.max_order_blocks_per_side < 1:
            raise ValueError("max_order_blocks_per_side must be >= 1")


def _obs_overlap(a: OrderBlock, b: OrderBlock, current_bar_index: int) -> bool:
    if a.ob_type != b.ob_type or a.is_breaker != b.is_breaker:
        return False
    ax2 = a.break_bar_index if a.break_bar_index is not None else current_bar_index + 1
    bx2 = b.break_bar_index if b.break_bar_index is not None else current_bar_index + 1
    x_overlap = min(ax2, bx2) - max(a.origin_bar_index, b.origin_bar_index)
    y_overlap = min(a.top, b.top) - max(a.bottom, b.bottom)
    return x_overlap > 0 and y_overlap > 0


def combine_overlapping_obs(zones: list[OrderBlock], current_bar_index: int) -> list[OrderBlock]:
    """Merge overlapping zones strictly within the same ``(ob_type, is_breaker)`` partition.

    Fixes the Flux Charts Pine bug where ``breaker := ob1.breaker or ob2.breaker`` silently
    invalidated active zones whenever they touched a historical broken zone.
    """
    working = list(zones)
    merged_any = True
    while merged_any:
        merged_any = False
        for i in range(len(working)):
            for j in range(i + 1, len(working)):
                a, b = working[i], working[j]
                if not _obs_overlap(a, b, current_bar_index):
                    continue
                first = a if a.origin_bar_index <= b.origin_bar_index else b
                break_idx: int | None = None
                break_ts: str | None = None
                if a.is_breaker:
                    assert a.break_bar_index is not None and b.break_bar_index is not None
                    if a.break_bar_index >= b.break_bar_index:
                        break_idx, break_ts = a.break_bar_index, a.break_timestamp
                    else:
                        break_idx, break_ts = b.break_bar_index, b.break_timestamp
                merged = OrderBlock(
                    ob_type=a.ob_type,
                    top=max(a.top, b.top),
                    bottom=min(a.bottom, b.bottom),
                    origin_bar_index=first.origin_bar_index,
                    origin_timestamp=first.origin_timestamp,
                    confirmed_bar_index=max(a.confirmed_bar_index, b.confirmed_bar_index),
                    origin_tick_volume=a.origin_tick_volume + b.origin_tick_volume,
                    is_breaker=a.is_breaker,
                    break_bar_index=break_idx,
                    break_timestamp=break_ts,
                    combined=True,
                )
                working[i] = merged
                del working[j]
                merged_any = True
                break
            if merged_any:
                break
    return working


def _locate_origin_candle(bars: list[OHLCBar], swing_idx: int, breakout_idx: int, ob_type: OBType) -> int:
    """Find the lowest-low (bull) or highest-high (bear) bar strictly in ``(swing_idx, breakout_idx)``.

    Fixes the Pine v5 inverted bullish initialization bug and the adjacent-swing reverse-loop
    bug that pulled breakout bar ``breakout_idx`` into the origin zone.
    """
    start = swing_idx + 1
    end = breakout_idx - 1
    if start > end:
        # Adjacent swing (breakout immediately follows swing): use the bar immediately before breakout.
        return max(0, breakout_idx - 1)
    best_idx = start
    if ob_type == "bull":
        best_val = bars[start].low
        for idx in range(start + 1, end + 1):
            if bars[idx].low < best_val:
                best_val = bars[idx].low
                best_idx = idx
    else:
        best_val = bars[start].high
        for idx in range(start + 1, end + 1):
            if bars[idx].high > best_val:
                best_val = bars[idx].high
                best_idx = idx
    return best_idx


def detect_order_blocks(bars: list[OHLCBar], config: OrderBlockConfig | None = None) -> list[OBBarSnapshot]:
    """Compute strictly causal, ATR-capped Order Blocks across the entire series (no 1750-bar cutoff)."""
    cfg = config or OrderBlockConfig()
    atr_series = wilder_atr(bars, cfg.atr_period)
    bull_list: list[OrderBlock] = []
    bear_list: list[OrderBlock] = []
    top_swing: tuple[int, float] | None = None
    top_crossed = False
    btm_swing: tuple[int, float] | None = None
    btm_crossed = False
    swing_type = -1  # 0 = high swing, 1 = low swing (mirrors Pine mode switch when right-only)
    prev_swing_type = -1
    snapshots: list[OBBarSnapshot] = []
    n = cfg.swing_length

    for t, bar in enumerate(bars):
        # 1. Update existing active/breaker zones on bar t before emitting new breaks.
        new_bull_breaker: OrderBlock | None = None
        new_bear_breaker: OrderBlock | None = None
        bull_retest: OrderBlock | None = None
        bear_retest: OrderBlock | None = None

        updated_bull: list[OrderBlock] = []
        for ob in bull_list:
            if not ob.is_breaker:
                inv_price = bar.low if cfg.end_method == "wick" else min(bar.open, bar.close)
                if inv_price < ob.bottom:
                    brk = replace(ob, is_breaker=True, break_bar_index=t, break_timestamp=bar.timestamp)
                    updated_bull.append(brk)
                    if new_bull_breaker is None:
                        new_bull_breaker = brk
                else:
                    updated_bull.append(ob)
                    # Retest requires touching the zone from above after the confirmation bar.
                    if t > ob.confirmed_bar_index and bar.low <= ob.top and bar.high >= ob.bottom and bar.close >= ob.bottom:
                        if bull_retest is None:
                            bull_retest = ob
            else:
                if bar.high <= ob.top:
                    updated_bull.append(ob)
        bull_list = updated_bull

        updated_bear: list[OrderBlock] = []
        for ob in bear_list:
            if not ob.is_breaker:
                inv_price = bar.high if cfg.end_method == "wick" else max(bar.open, bar.close)
                if inv_price > ob.top:
                    brk = replace(ob, is_breaker=True, break_bar_index=t, break_timestamp=bar.timestamp)
                    updated_bear.append(brk)
                    if new_bear_breaker is None:
                        new_bear_breaker = brk
                else:
                    updated_bear.append(ob)
                    if t > ob.confirmed_bar_index and bar.high >= ob.bottom and bar.low <= ob.top and bar.close <= ob.top:
                        if bear_retest is None:
                            bear_retest = ob
            else:
                if bar.low >= ob.bottom:
                    updated_bear.append(ob)
        bear_list = updated_bear

        # 2. Check breakouts of the most recently confirmed swings BEFORE registering bar t's new swing
        #    (so bar t cannot simultaneously invent and break the exact same swing).
        new_bull_ob: OrderBlock | None = None
        new_bear_ob: OrderBlock | None = None
        cur_atr = atr_series[t]

        if top_swing is not None and not top_crossed and bar.close > top_swing[1]:
            top_crossed = True
            if cur_atr is not None and cur_atr > 0:
                origin_idx = _locate_origin_candle(bars, top_swing[0], t, "bull")
                origin_bar = bars[origin_idx]
                height = origin_bar.high - origin_bar.low
                if 0 < height <= cur_atr * cfg.max_atr_mult:
                    new_bull_ob = OrderBlock(
                        ob_type="bull",
                        top=origin_bar.high,
                        bottom=origin_bar.low,
                        origin_bar_index=origin_idx,
                        origin_timestamp=origin_bar.timestamp,
                        confirmed_bar_index=t,
                        origin_tick_volume=origin_bar.volume,
                    )
                    bull_list.insert(0, new_bull_ob)
                    if len(bull_list) > cfg.max_order_blocks_per_side:
                        bull_list.pop()

        if btm_swing is not None and not btm_crossed and bar.close < btm_swing[1]:
            btm_crossed = True
            if cur_atr is not None and cur_atr > 0:
                origin_idx = _locate_origin_candle(bars, btm_swing[0], t, "bear")
                origin_bar = bars[origin_idx]
                height = origin_bar.high - origin_bar.low
                if 0 < height <= cur_atr * cfg.max_atr_mult:
                    new_bear_ob = OrderBlock(
                        ob_type="bear",
                        top=origin_bar.high,
                        bottom=origin_bar.low,
                        origin_bar_index=origin_idx,
                        origin_timestamp=origin_bar.timestamp,
                        confirmed_bar_index=t,
                        origin_tick_volume=origin_bar.volume,
                    )
                    bear_list.insert(0, new_bear_ob)
                    if len(bear_list) > cfg.max_order_blocks_per_side:
                        bear_list.pop()

        # 3. Causal swing confirmation at center = t - n.
        if cfg.require_left_confirmation:
            if t >= 2 * n:
                center = t - n
                c_hi, c_lo = bars[center].high, bars[center].low
                is_hi = all(bars[k].high < c_hi for k in range(center - n, center)) and all(
                    bars[k].high <= c_hi for k in range(center + 1, t + 1)
                )
                is_lo = all(bars[k].low > c_lo for k in range(center - n, center)) and all(
                    bars[k].low >= c_lo for k in range(center + 1, t + 1)
                )
                if is_hi:
                    top_swing = (center, c_hi)
                    top_crossed = False
                if is_lo:
                    btm_swing = (center, c_lo)
                    btm_crossed = False
        elif t >= n:
            center = t - n
            right_high = max(bars[k].high for k in range(center + 1, t + 1))
            right_low = min(bars[k].low for k in range(center + 1, t + 1))
            prev_swing_type = swing_type
            if bars[center].high > right_high:
                swing_type = 0
            elif bars[center].low < right_low:
                swing_type = 1
            if swing_type == 0 and prev_swing_type != 0:
                top_swing = (center, bars[center].high)
                top_crossed = False
            if swing_type == 1 and prev_swing_type != 1:
                btm_swing = (center, bars[center].low)
                btm_crossed = False

        if cfg.combine_overlapping:
            bull_list = combine_overlapping_obs(bull_list, t)
            bear_list = combine_overlapping_obs(bear_list, t)

        snapshots.append(
            OBBarSnapshot(
                bar_index=t,
                timestamp=bar.timestamp,
                atr=cur_atr,
                active_bull_obs=tuple(z for z in bull_list if not z.is_breaker),
                active_bear_obs=tuple(z for z in bear_list if not z.is_breaker),
                bull_breakers=tuple(z for z in bull_list if z.is_breaker),
                bear_breakers=tuple(z for z in bear_list if z.is_breaker),
                new_bull_ob=new_bull_ob,
                new_bear_ob=new_bear_ob,
                new_bull_breaker=new_bull_breaker,
                new_bear_breaker=new_bear_breaker,
                bull_retest=bull_retest,
                bear_retest=bear_retest,
            )
        )
    return snapshots
