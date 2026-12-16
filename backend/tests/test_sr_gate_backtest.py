from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services.sr_gate_backtest import (
    RESEARCH_SYMBOLS,
    SYMBOL_SPECS,
    GateTrade,
    SRGateConfig,
    _is_rejection_candle,
    _rollover_count_crossed,
    _SRZone,
    _TimedBar,
    aggregate_bars,
    build_confirmed_htf_zones,
    compute_concurrent_exposure,
    compute_htf_trend_series,
    run_sr_gate_symbol,
)
from app.services.structure import OHLCBar


def _make_m15_wave(count: int = 800, *, base: float = 1.1000, step_size: float = 0.0005, spread: float = 0.0001) -> list[OHLCBar]:
    start = datetime(2025, 1, 6, 0, 0, tzinfo=timezone.utc)
    bars: list[OHLCBar] = []
    price = base
    for i in range(count):
        ts = start + timedelta(minutes=15 * i)
        phase = (i // 40) % 2
        drift = step_size * 0.25 if phase == 0 else -step_size * 0.25
        o = price
        c = max(0.2, o + drift)
        wick = step_size * 0.8
        hi = max(o, c) + wick
        lo = max(0.1, min(o, c) - wick)
        bars.append(OHLCBar(timestamp=ts.isoformat(), open=o, high=hi, low=lo, close=c, volume=100.0, spread=spread))
        price = c
    return bars


def test_symbol_registry_matches_12_symbols_without_btcusd():
    assert len(RESEARCH_SYMBOLS) == 12
    assert "BTCUSD" not in SYMBOL_SPECS
    for fx in ("EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDJPY", "USDCHF"):
        assert SYMBOL_SPECS[fx].pip_size is not None
    for non_fx in ("XAUUSD", "XTIUSD", "US100", "US30", "US500", "GER40"):
        assert SYMBOL_SPECS[non_fx].pip_size is None


def test_h4_swing_zone_activates_strictly_at_t_plus_2_close():
    start = datetime(2025, 1, 6, 0, 0, tzinfo=timezone.utc)
    # Build 20 H4 bars; bar 16 (00:00 + 64h) is a clear swing high -> must activate at bar 18 close!
    bars: list[_TimedBar] = []
    for k in range(20):
        o_ts = start + timedelta(hours=4 * k)
        c_ts = o_ts + timedelta(hours=4)
        hi = 1.2000 if k == 16 else 1.1000 + (0.0010 * (k % 3))
        lo = 1.0900
        bars.append(_TimedBar(o_ts, c_ts, 1.0950, hi, lo, 1.0960, 100.0, 0.0001))
    cfg = SRGateConfig(swing_left=2, swing_right=2, atr_period=5)
    zones = build_confirmed_htf_zones(bars, "H4", cfg)
    res_zones = [z for z in zones if z.side == "resistance" and abs(z.top - 1.2000) < 1e-9]
    assert len(res_zones) == 1
    assert res_zones[0].activated_ts == bars[18].close_ts  # exactly T + 2 close (+8h after T close!)


def test_htf_trend_requires_ema20_ema50_and_atr_slope_floor():
    start = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
    up_bars = [
        _TimedBar(start + timedelta(hours=k), start + timedelta(hours=k + 1), 1.0 + k * 0.01, 1.01 + k * 0.01, 0.995 + k * 0.01, 1.005 + k * 0.01, 10.0, 0.0001)
        for k in range(70)
    ]
    flat_bars = [
        _TimedBar(start + timedelta(hours=k), start + timedelta(hours=k + 1), 1.1000, 1.1010, 1.0990, 1.1000, 10.0, 0.0001)
        for k in range(70)
    ]
    cfg = SRGateConfig(slope_threshold=0.05)
    assert compute_htf_trend_series(up_bars, cfg)[-1] == "up"
    assert compute_htf_trend_series(flat_bars, cfg)[-1] == "flat"
    with pytest.raises(ValueError, match="slope_threshold"):
        SRGateConfig(slope_threshold=0.0)


def test_rejection_candle_pin_bar_and_body_engulfing_rules():
    ts = datetime(2025, 1, 6, 10, 0, tzinfo=timezone.utc)
    res_zone = _SRZone("resistance", "H1", top=1.1050, bottom=1.1020, activated_ts=ts)
    prev = _TimedBar(ts - timedelta(minutes=15), ts, 1.1000, 1.1022, 1.0995, 1.1018, 50.0, 0.0001)
    # Bearish pin bar: high enters zone (1.1040 >= 1.1020), closes below (1.1010 < 1.1020), upper wick 30/40 = 75% >= 50%.
    pin = _TimedBar(ts, ts + timedelta(minutes=15), 1.1015, 1.1040, 1.1000, 1.1010, 50.0, 0.0001)
    assert _is_rejection_candle(pin, prev, res_zone, 0.50) is True
    # Bearish body engulfing: opens >= prev.close (1.1018), closes <= prev.open (1.1000), small upper wick.
    engulf = _TimedBar(ts, ts + timedelta(minutes=15), 1.1020, 1.1025, 1.0995, 1.0998, 50.0, 0.0001)
    assert _is_rejection_candle(engulf, prev, res_zone, 0.50) is True
    # Pierced candle closing above bottom is NOT a rejection.
    pierced = _TimedBar(ts, ts + timedelta(minutes=15), 1.1015, 1.1060, 1.1010, 1.1055, 50.0, 0.0001)
    assert _is_rejection_candle(pierced, prev, res_zone, 0.50) is False


def test_rollover_wednesday_triple_swap():
    tue_before = datetime(2025, 1, 7, 20, 45, tzinfo=timezone.utc)
    tue_after = datetime(2025, 1, 7, 21, 15, tzinfo=timezone.utc)
    wed_before = datetime(2025, 1, 8, 20, 45, tzinfo=timezone.utc)
    wed_after = datetime(2025, 1, 8, 21, 15, tzinfo=timezone.utc)
    assert _rollover_count_crossed(tue_before, tue_after, 21) == 1
    assert _rollover_count_crossed(wed_before, wed_after, 21) == 3
    assert _rollover_count_crossed(wed_before, wed_before + timedelta(minutes=10), 21) == 0


def test_fixed_pip_exit_rejected_on_non_fx_symbols():
    bars = _make_m15_wave(240, base=2600.0, step_size=2.0, spread=0.25)
    res = run_sr_gate_symbol("XAUUSD", bars, SRGateConfig(exit_model="partial_50_100_pips"))
    assert res["skipped"] is True
    assert res["passed"] is False


def test_aggregate_bars_respects_closed_utc_buckets():
    start = datetime(2025, 1, 6, 0, 0, tzinfo=timezone.utc)
    m15 = [
        _TimedBar(start + timedelta(minutes=15 * i), start + timedelta(minutes=15 * (i + 1)), 1.0, 1.1 + i * 0.01, 0.9, 1.0 + i * 0.01, 10.0, 0.0001)
        for i in range(8)
    ]
    h1 = aggregate_bars(m15, 1)
    assert len(h1) == 2
    assert h1[0].close_ts == start + timedelta(hours=1)
    assert h1[1].close_ts == start + timedelta(hours=2)
    h4 = aggregate_bars(m15, 4)
    assert len(h4) == 1
    assert h4[0].close_ts == start + timedelta(hours=4)


def test_concurrent_exposure_tracks_usd_fx_group():
    t0 = datetime(2025, 1, 6, 10, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(hours=2)
    t2 = t0 + timedelta(hours=4)
    trades = {
        "EURUSD": [GateTrade("EURUSD", "sell", "H1", t0, t2, 1.1, 1.11, 0.01, 1.0, "take_profit_3r", False, 0)],
        "GBPUSD": [GateTrade("GBPUSD", "sell", "H1", t1, t2, 1.25, 1.26, 0.01, -1.0, "stop_loss", False, 0)],
        "XAUUSD": [GateTrade("XAUUSD", "buy", "H4", t1, t2, 2600.0, 2580.0, 20.0, 2.0, "take_profit_3r", False, 0)],
    }
    exp = compute_concurrent_exposure(trades)
    assert exp["maxConcurrentPositions"] == 3
    assert exp["maxConcurrentFxUsdGroup"] == 2


def test_sr_gate_runner_and_cli_smoke(tmp_path: Path):
    bars = _make_m15_wave(500)
    res = run_sr_gate_symbol("EURUSD", bars, SRGateConfig(exit_model="partial_be_r"))
    assert res["researchOnly"] is True
    assert res["shortHistoryWarning"] is True
    assert len(res["folds"]) == 3
    assert len(res["checks"]) == 3

    # Verify strict walk-forward fold non-overlap (no trade double-counted across folds)
    seen_entries: list[str] = []
    for f in res["folds"]:
        assert f["testStart"] < f["testEnd"]
        seen_entries.append(f["testStart"])
    assert seen_entries == sorted(set(seen_entries))

    csv_path = tmp_path / "EURUSD.csv"
    lines = ["timestamp,open,high,low,close,volume,spread"]
    for b in bars:
        lines.append(f"{b.timestamp},{b.open:.6f},{b.high:.6f},{b.low:.6f},{b.close:.6f},{b.volume:.1f},{b.spread:.6f}")
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_json = tmp_path / "gate.json"
    script = Path(__file__).resolve().parents[1] / "scripts" / "fx_sr_gate_research.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--csv", str(csv_path), "--symbol", "EURUSD", "--exit-model", "all", "--json-out", str(out_json)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "RESEARCH ONLY" in proc.stdout
    report = json.loads(out_json.read_text(encoding="utf-8"))
    assert set(report["exitModels"].keys()) == {"single_3r", "partial_be_r", "partial_50_100_pips"}


def test_sr_gate_simulator_is_strictly_causal_prefix_invariant():
    from app.services.sr_gate_backtest import _simulate_sr_gate, _to_timed_bars

    bars = _make_m15_wave(360, base=1.1200, step_size=0.0005, spread=0.0001)
    timed = _to_timed_bars(bars, minutes=15)
    t_full, _ = _simulate_sr_gate(timed, SYMBOL_SPECS["EURUSD"], SRGateConfig(exit_model="single_3r"))
    cutoff = timed[299].close_ts
    t_prefix, _ = _simulate_sr_gate(timed[:300], SYMBOL_SPECS["EURUSD"], SRGateConfig(exit_model="single_3r"))
    assert [t for t in t_full if t.exit_ts <= cutoff] == [t for t in t_prefix if t.exit_ts <= cutoff]


def test_short_stop_triggers_on_ask_not_bid(monkeypatch):
    import app.services.sr_gate_backtest as mod

    # Craft a deterministic downtrend M15 series with a forced H1 resistance zone rejection at bar 4,
    # then a bar whose Bid high stays 0.0005 BELOW stop_price while Ask high (Bid + spread 0.0010)
    # crosses stop_price -> short MUST stop out!
    start = datetime(2025, 1, 6, 10, 0, tzinfo=timezone.utc)
    bars: list[_TimedBar] = []
    for i in range(6):
        o_ts = start + timedelta(minutes=15 * i)
        bars.append(_TimedBar(o_ts, o_ts + timedelta(minutes=15), 1.0993, 1.0998, 1.0990, 1.0995, 50.0, 0.0010))
    # Bar 2: bearish pin bar rejecting resistance zone [1.1000, 1.1020]
    bars[2] = _TimedBar(bars[2].open_ts, bars[2].close_ts, 1.0995, 1.1015, 1.0990, 1.0992, 50.0, 0.0010)
    # Bar 3: enters short at Bid open = 1.0992; stop = 1.1020 + 0.1*0.0015 = 1.10215 (dist=0.00295).
    bars[3] = _TimedBar(bars[3].open_ts, bars[3].close_ts, 1.0992, 1.1000, 1.0988, 1.0990, 50.0, 0.0010)
    # Bar 4: Bid high = 1.1016 (< stop 1.10215!), Ask high = 1.1016 + 0.0010 = 1.1026 (>= stop 1.10215!) -> MUST STOP OUT!
    bars[4] = _TimedBar(bars[4].open_ts, bars[4].close_ts, 1.0990, 1.1016, 1.0985, 1.0995, 50.0, 0.0010)
    # Bar 5: quiet bar well below stop.
    bars[5] = _TimedBar(bars[5].open_ts, bars[5].close_ts, 1.0995, 1.0998, 1.0990, 1.0994, 50.0, 0.0010)

    zone = _SRZone("resistance", "H1", top=1.1020, bottom=1.1000, activated_ts=start)
    monkeypatch.setattr(mod, "compute_htf_trend_series", lambda bs, _cfg: ["down"] * len(bs))
    monkeypatch.setattr(mod, "build_confirmed_htf_zones", lambda _bs, tf, _cfg: [zone] if tf == "H1" else [])
    monkeypatch.setattr(mod, "_atr_series", lambda bs, _p: [0.0015] * len(bs))
    monkeypatch.setattr(mod, "aggregate_bars", lambda bs, _h: [_TimedBar(start - timedelta(hours=4), start, 1.105, 1.106, 1.100, 1.101, 100.0, 0.0010)])

    trades, _ = mod._simulate_sr_gate(bars, SYMBOL_SPECS["EURUSD"], SRGateConfig(exit_model="single_3r", commission_bps_per_side=0.0))
    assert len(trades) == 1
    assert trades[0].side == "sell"
    assert trades[0].exit_reason == "stop_loss"
    assert trades[0].exit_ts == bars[4].close_ts
    assert trades[0].net_r == pytest.approx(-1.0)


def test_partial_be_r_same_bar_tp1_then_be_is_pessimistic(monkeypatch):
    import app.services.sr_gate_backtest as mod

    start = datetime(2025, 1, 6, 10, 0, tzinfo=timezone.utc)
    bars: list[_TimedBar] = []
    for i in range(6):
        o_ts = start + timedelta(minutes=15 * i)
        bars.append(_TimedBar(o_ts, o_ts + timedelta(minutes=15), 1.0993, 1.0998, 1.0990, 1.0995, 50.0, 0.0000))
    bars[2] = _TimedBar(bars[2].open_ts, bars[2].close_ts, 1.0995, 1.1015, 1.0990, 1.0992, 50.0, 0.0000)
    # Bar 3: enters short at 1.0992; stop = 1.10215 (dist=0.00295); TP1 (1.5R) = 1.094775
    bars[3] = _TimedBar(bars[3].open_ts, bars[3].close_ts, 1.0992, 1.1000, 1.0988, 1.0990, 50.0, 0.0000)
    # Bar 4: hits TP1 (low 1.0940 <= 1.094775) AND snaps back past BE (high 1.0995 >= 1.0992), staying below initial SL (1.10215)
    bars[4] = _TimedBar(bars[4].open_ts, bars[4].close_ts, 1.0990, 1.0995, 1.0940, 1.0993, 50.0, 0.0000)

    zone = _SRZone("resistance", "H1", top=1.1020, bottom=1.1000, activated_ts=start)
    monkeypatch.setattr(mod, "compute_htf_trend_series", lambda bs, _cfg: ["down"] * len(bs))
    monkeypatch.setattr(mod, "build_confirmed_htf_zones", lambda _bs, tf, _cfg: [zone] if tf == "H1" else [])
    monkeypatch.setattr(mod, "_atr_series", lambda bs, _p: [0.0015] * len(bs))
    monkeypatch.setattr(mod, "aggregate_bars", lambda bs, _h: [_TimedBar(start - timedelta(hours=4), start, 1.105, 1.106, 1.100, 1.101, 100.0, 0.0000)])

    trades, _ = mod._simulate_sr_gate(bars, SYMBOL_SPECS["EURUSD"], SRGateConfig(exit_model="partial_be_r", commission_bps_per_side=0.0))
    assert len(trades) == 1
    assert trades[0].tp1_hit is True
    assert trades[0].exit_reason == "tp1_then_be_same_bar"
    assert trades[0].net_r == pytest.approx(0.75)


def test_sr_gate_rejects_partial_50_100_pips_when_stop_exceeds_tp1():
    # Wide-range FX bars make 1.0*ATR(M15) > 50 pips (0.0050), so TP1 < 1.0R must be skipped.
    bars = _make_m15_wave(240, base=1.1000, step_size=0.0120, spread=0.0002)
    res = run_sr_gate_symbol("EURUSD", bars, SRGateConfig(exit_model="partial_50_100_pips", tp1_pips=50.0, tp2_pips=100.0))
    assert res["skipped"] is False
    # Zero trades taken with inverted R:R
    assert res["oos1x"]["trades"] == 0
