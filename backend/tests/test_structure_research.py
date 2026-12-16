from __future__ import annotations

import json
import math
import random
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.services.structure import (
    OHLCBar,
    OrderBlock,
    OrderBlockConfig,
    SRChannelConfig,
    _cluster_sr_channels,
    _locate_origin_candle,
    combine_overlapping_obs,
    detect_order_blocks,
    detect_sr_channels,
    load_ohlc_csv,
    wilder_atr,
)
from app.services.structure_backtest import StructureBacktestConfig, run_structure_backtest


def _make_synthetic_bars(count: int = 240, *, seed: int = 7) -> list[OHLCBar]:
    rng = random.Random(seed)
    bars: list[OHLCBar] = []
    price = 2000.0
    start = date(2024, 1, 2)
    cursor = start
    while len(bars) < count:
        if cursor.weekday() >= 5:
            cursor += timedelta(days=1)
            continue
        wave = math.sin(len(bars) / 9.0) * 6.0
        o = price
        c = max(100.0, o + wave + rng.gauss(0.0, 5.0))
        hi = max(o, c) + abs(rng.gauss(2.0, 1.5))
        lo = max(50.0, min(o, c) - abs(rng.gauss(2.0, 1.5)))
        bars.append(OHLCBar(timestamp=cursor.isoformat(), open=o, high=hi, low=lo, close=c, volume=100.0 + len(bars), spread=0.3))
        price = c
        cursor += timedelta(days=1)
    return bars


def test_ohlc_bar_validation_and_csv_loader(tmp_path: Path):
    with pytest.raises(ValueError, match="high"):
        OHLCBar(timestamp="2025-01-01", open=10.0, high=9.5, low=9.0, close=9.8)
    with pytest.raises(ValueError, match="finite"):
        OHLCBar(timestamp="2025-01-01", open=float("nan"), high=10.0, low=9.0, close=9.5)

    csv_file = tmp_path / "mt5.csv"
    csv_file.write_text(
        "time,open,high,low,close,tick_volume,spread\n"
        "2025-01-01,1.1000,1.1050,1.0980,1.1020,500,0.0002\n"
        "2025-01-02,1.1020,1.1060,1.1000,1.1040,600,0.0002\n",
        encoding="utf-8",
    )
    loaded = load_ohlc_csv(csv_file)
    assert len(loaded) == 2
    assert loaded[0].volume == pytest.approx(500.0)
    assert loaded[1].spread == pytest.approx(0.0002)

    non_mono = tmp_path / "bad.csv"
    non_mono.write_text(
        "time,open,high,low,close\n"
        "2025-01-02,1.1,1.2,1.0,1.1\n"
        "2025-01-01,1.1,1.2,1.0,1.1\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="strictly increasing"):
        load_ohlc_csv(non_mono)


def test_wilder_atr_is_causal_and_finite():
    bars = _make_synthetic_bars(40)
    atr_full = wilder_atr(bars, period=10)
    atr_prefix = wilder_atr(bars[:25], period=10)
    assert atr_full[:9] == [None] * 9
    assert atr_full[9] is not None and atr_full[9] > 0
    assert atr_full[:25] == atr_prefix


def test_sr_channel_engulfing_candle_counts_as_touch():
    # Two pivots near 100.0 -> channel [99.8, 100.2].
    # One engulfing candle spanning [95.0, 105.0] MUST be counted as a touch
    # (Pine script's `high <= hi and high >= lo or low <= hi and low >= lo` missed it!).
    bars = [
        OHLCBar(timestamp="2025-01-01", open=99.9, high=100.2, low=99.8, close=100.0),
        OHLCBar(timestamp="2025-01-02", open=96.0, high=105.0, low=95.0, close=104.0),  # engulfs channel
        OHLCBar(timestamp="2025-01-03", open=104.0, high=106.0, low=103.5, close=105.0),  # does NOT touch
    ]
    cfg = SRChannelConfig(pivot_period=2, min_pivots=2, max_channels=3, loopback=10)
    ch = _cluster_sr_channels(bars, 2, [(0, 99.8), (1, 100.2)], max_width=1.0, cfg=cfg)
    assert len(ch) == 1
    assert ch[0].pivot_count == 2
    assert ch[0].touches == 2  # bar 0 AND engulfing bar 1 (NOT bar 2)


def test_sr_channel_is_strictly_causal_no_lookahead():
    bars = _make_synthetic_bars(160, seed=11)
    cfg = SRChannelConfig(pivot_period=5, atr_period=10, channel_atr_mult=0.8)
    full = detect_sr_channels(bars, cfg)
    prefix = detect_sr_channels(bars[:100], cfg)
    assert full[:100] == prefix


def test_sr_channel_atr_width_resists_news_spike_bloat():
    # Single huge spike bar on bar 50 widens 300-bar (high - low) by 10x,
    # whereas Wilder ATR stays tightly bounded over the following quiet regime.
    bars = _make_synthetic_bars(120, seed=3)
    spike_bar = OHLCBar(timestamp=bars[50].timestamp, open=2000.0, high=2800.0, low=1200.0, close=2005.0)
    spiked = bars[:50] + [spike_bar] + bars[51:]
    atr_spiked = wilder_atr(spiked, period=14)[-1]
    assert atr_spiked is not None
    raw_range_width = (max(b.high for b in spiked) - min(b.low for b in spiked)) * 0.05
    atr_width = atr_spiked * 0.75
    assert atr_width < raw_range_width


def test_ob_fixes_inverted_bull_bounds_and_adjacent_swing_loop():
    bars = [
        OHLCBar(timestamp="2025-01-01", open=100.0, high=105.0, low=99.0, close=104.0),  # swing_idx = 0
        OHLCBar(timestamp="2025-01-02", open=104.0, high=110.0, low=103.0, close=109.0),  # breakout bar = 1 (adjacent!)
    ]
    # Pine's `for i = 1 to (bar_index - top.x) - 1` counted down to i = 0 (breakout bar!).
    # Our helper must return index 0 (never breakout bar 1).
    assert _locate_origin_candle(bars, 0, 1, "bull") == 0

    # Normal multi-bar window picks lowest low strictly in (swing_idx, breakout_idx)
    bars2 = [
        OHLCBar(timestamp="2025-01-01", open=100.0, high=105.0, low=99.0, close=104.0),  # swing_idx = 0
        OHLCBar(timestamp="2025-01-02", open=103.0, high=104.0, low=97.0, close=98.0),  # origin low = 97.0
        OHLCBar(timestamp="2025-01-03", open=98.0, high=101.0, low=97.5, close=100.5),
        OHLCBar(timestamp="2025-01-04", open=100.5, high=110.0, low=90.0, close=108.0),  # breakout bar with lower wick 90.0 (excluded!)
    ]
    assert _locate_origin_candle(bars2, 0, 3, "bull") == 1

    # Verify emitted bull OB always satisfies top >= bottom
    synth = _make_synthetic_bars(200, seed=19)
    snaps = detect_order_blocks(synth, OrderBlockConfig(swing_length=4, atr_period=10, max_atr_mult=3.0))
    bulls = [s.new_bull_ob for s in snaps if s.new_bull_ob is not None]
    assert bulls, "Expected at least one bullish OB in synthetic wave series"
    for ob in bulls:
        assert ob.top > ob.bottom
        assert ob.origin_bar_index < ob.confirmed_bar_index


def test_ob_combine_never_merges_active_with_breaker():
    active = OrderBlock(
        ob_type="bull", top=105.0, bottom=100.0,
        origin_bar_index=10, origin_timestamp="2025-01-10", confirmed_bar_index=15,
        origin_tick_volume=100.0, is_breaker=False,
    )
    breaker = OrderBlock(
        ob_type="bull", top=104.0, bottom=99.0,
        origin_bar_index=12, origin_timestamp="2025-01-12", confirmed_bar_index=16,
        origin_tick_volume=200.0, is_breaker=True, break_bar_index=20, break_timestamp="2025-01-20",
    )
    result = combine_overlapping_obs([active, breaker], current_bar_index=25)
    assert len(result) == 2
    assert sum(1 for z in result if not z.is_breaker) == 1
    assert sum(1 for z in result if z.is_breaker) == 1


def test_ob_detector_is_strictly_causal_and_ignores_1750_cutoff():
    # 1,850 bars (> Flux Charts' 1,750 maxDistanceToLastBar) — bar 50's snapshot must match identically
    # whether evaluated on 1,850 bars or on a 120-bar prefix.
    bars = _make_synthetic_bars(1850, seed=5)
    cfg = OrderBlockConfig(swing_length=4, atr_period=10, max_atr_mult=2.5)
    full = detect_order_blocks(bars, cfg)
    prefix = detect_order_blocks(bars[:120], cfg)
    assert full[:120] == prefix
    # Bar 50..120 must still detect zones (no last_bar_index - 1750 suppression)
    assert any(s.new_bull_ob or s.new_bear_ob for s in full[:120])


def test_structure_backtest_executes_next_bar_open_and_penalizes_2x_costs():
    from app.services.structure_backtest import _simulate_trades

    bars = _make_synthetic_bars(320, seed=42)
    cfg = StructureBacktestConfig(strategy="sr_breakout", fee_bps=4.0, slippage_bps=2.0, min_test_trades=1)
    result = run_structure_backtest(bars, cfg)
    assert result["researchOnly"] is True
    assert result["splitIndices"]["trainEnd"] == 192
    assert result["splitIndices"]["valEnd"] == 256
    assert len(result["checks"]) == 6
    assert result["test"]["trades"] >= 1
    assert result["testStress2x"]["annualReturnPct"] < result["test"]["annualReturnPct"]

    trades, _ = _simulate_trades(bars, cfg, cost_mult=1.0)
    assert trades
    first = trades[0]
    bar = bars[first.entry_bar]
    per_side = (cfg.fee_bps + cfg.slippage_bps) / 10_000.0
    expected_fill = (
        (bar.open + 0.5 * bar.spread) * (1.0 + per_side)
        if first.side == "buy"
        else (bar.open - 0.5 * bar.spread) * (1.0 - per_side)
    )
    assert first.entry_price == pytest.approx(expected_fill)


def test_structure_backtest_cli_runs_on_csv(tmp_path: Path):
    bars = _make_synthetic_bars(160, seed=13)
    csv_path = tmp_path / "xau_d1.csv"
    lines = ["timestamp,open,high,low,close,volume,spread"]
    for b in bars:
        lines.append(f"{b.timestamp},{b.open:.4f},{b.high:.4f},{b.low:.4f},{b.close:.4f},{b.volume:.1f},{b.spread:.2f}")
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_json = tmp_path / "report.json"
    script = Path(__file__).resolve().parents[1] / "scripts" / "fx_structure_research.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--csv", str(csv_path), "--strategy", "all", "--json-out", str(out_json)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "RESEARCH ONLY" in proc.stdout
    report = json.loads(out_json.read_text(encoding="utf-8"))
    assert [r["strategy"] for r in report] == ["sr_breakout", "sr_bounce", "ob_retest", "ob_breaker"]
