from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.fx_scoreboard import (
    build_report,
    build_trades,
    main,
    parse_magic_map,
    parse_mt5_account_file,
    render_markdown,
)


def _write_sample_inputs(tmp_path: Path) -> tuple[Path, Path]:
    account_file = tmp_path / "ABXIC_TRADE_ACCOUNT_V1.txt"
    # Broker server offset = 0; 2 closed trades (1 runner win, 1 copier loss) + 2 open positions (1 missing SL)
    lines = [
        "ABXIC_TRADE_ACCOUNT_V1",
        "cid_demo_001",
        "2026-12-16T10:00:00Z",
        "0",
        "MAGIC\t731306",
        "CURRENCY\tUSD",
        # Position 101: BUY XAUUSD, runner strategy, requested 2500.0, filled 2500.5 (slippage +0.5), SL 2490.5 (dist 10), exited TP 2520.5
        "DEAL\t1\t1765872000\tXAUUSD\t0\t0\t0.10\t2500.50\t0.00\t-0.70\t0.00\t0.00\t731306\t101\t1001",
        "DEAL\t2\t1765875600\tXAUUSD\t1\t1\t0.10\t2520.50\t200.00\t-0.70\t-0.60\t0.00\t731306\t101\t1002",
        # Position 102: BUY EURUSD, TG copier magic 731304, lost -100 USD + costs
        "DEAL\t3\t1765879200\tEURUSD\t0\t0\t1.00\t1.10000\t0.00\t-3.50\t0.00\t0.00\t731304\t102\t1003",
        "DEAL\t4\t1765882800\tEURUSD\t1\t1\t1.00\t1.09900\t-100.00\t-3.50\t0.00\t0.00\t731304\t102\t1004",
        # Open positions: BUY EURUSD (no SL!) + SELL GBPUSD (with SL) -> net USD cancels to 0, gross = 0.20
        "POS\t201\tEURUSD\t0\t0.10\t1.10000\t0.0\t1.10500\t10.00\t731304\t1765886400\t201",
        "POS\t202\tGBPUSD\t1\t0.10\t1.27000\t1.27300\t1.26400\t-5.00\t731306\t1765886400\t202",
        "END\t2",
    ]
    account_file.write_text("\n".join(lines), encoding="utf-8")

    orders_file = tmp_path / "orders.jsonl"
    events = [
        {
            "kind": "REQUEST",
            "request_id": "req_1",
            "rc_strategy_id": "donchian_breakout-a26b0663:XAUUSD",
            "price": 2500.0,
            "stop_loss": 2490.5,
            "take_profit": 2520.5,
        },
        {
            "kind": "ACK",
            "request_id": "req_1",
            "status": "FILLED",
            "deal": 1,
            "order": 1001,
            "price": 2500.5,
            "ts_utc": "2026-12-16T08:00:00Z",
        },
    ]
    orders_file.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    return account_file, orders_file


def test_scoreboard_joins_deals_slippage_costs_and_open_exposure(tmp_path: Path):
    account_file, orders_file = _write_sample_inputs(tmp_path)
    magic_map = parse_magic_map("731304=TG_VIP_COPIER")
    runner_magic, currency, deals, open_positions = parse_mt5_account_file(account_file)
    assert runner_magic == 731306
    assert currency == "USD"

    trades = build_trades(
        runner_magic=runner_magic,
        deals=deals,
        open_positions=open_positions,
        orders_path=orders_file,
        magic_map=magic_map,
    )
    assert len(trades) == 2

    gold = next(t for t in trades if t["symbol"] == "XAUUSD")
    assert gold["strategy"] == "donchian_breakout-a26b0663:XAUUSD"
    assert gold["entry_slippage"] == pytest.approx(0.5)
    assert gold["entry_slippage_r"] == pytest.approx(0.05)
    assert gold["net_usd"] == pytest.approx(198.0)
    assert gold["costs_usd"] == pytest.approx(-2.0)
    assert gold["r_multiple"] == pytest.approx(1.98)
    assert gold["exit_kind"] == "TP"

    eur = next(t for t in trades if t["symbol"] == "EURUSD")
    assert eur["strategy"] == "TG_VIP_COPIER"
    assert eur["net_usd"] == pytest.approx(-107.0)

    report = build_report(trades, open_positions, currency=currency, magic_map=magic_map, min_trades_for_verdict=1)
    assert report["external_order_sent"] is False
    assert report["overall"]["net_usd"] == pytest.approx(91.0)
    assert report["by_strategy"]["TG_VIP_COPIER"]["verdict"] == "BLEED"
    assert report["by_strategy"]["donchian_breakout-a26b0663:XAUUSD"]["verdict"] == "PROFITABLE"
    assert report["open_exposure"]["missing_stop_loss_count"] == 1
    assert report["open_exposure"]["lot_exposure_by_bucket"]["USD"] == {"gross_lots": 0.2, "net_lots": 0.0}

    md = render_markdown(report)
    assert "TG_VIP_COPIER" in md
    assert "BLEED" in md
    assert "Missing SL:** 1" in md


def test_scoreboard_cli_supports_usc_cent_conversion_and_json_output(tmp_path: Path):
    account_file, orders_file = _write_sample_inputs(tmp_path)
    out_json = tmp_path / "scoreboard.json"
    exit_code = main([
        "--account-file", str(account_file),
        "--orders-jsonl", str(orders_file),
        "--magic-map", "731304=TG_VIP_COPIER",
        "--usd-per-ccy", "0.01",
        "--min-trades", "1",
        "--json-out", str(out_json),
    ])
    assert exit_code == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["overall"]["net_usd"] == pytest.approx(0.91)
