from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from abutron_risk_core import (
    AccountRiskState,
    FxConversionError,
    OrderIntent,
    RiskPolicyManifest,
    RiskPolicyScope,
    SafetyLimitSubCode,
    compute_safe_lot_size,
    evaluate_order_intent,
    fail_closed_usd_per_ccy,
    generate_ed25519_keypair,
    sign_manifest,
    tier_account_limits,
    tier_volatility_config,
)
from scripts.fx_config_audit import audit_systemd_tree
from scripts.fx_config_audit import main as audit_main
from scripts.fx_risk_gate import evaluate_snapshot_gate
from scripts.fx_risk_gate import main as gate_main
from scripts.fx_scoreboard import (
    build_report,
    build_trades,
    load_orders_jsonl_with_quality,
    parse_mt5_account_file_with_quality,
    render_markdown,
)

NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)


def _signed_demo_manifest(priv: bytes, *, tier: str = "demo", environment: str = "demo"):
    manifest = RiskPolicyManifest(
        policy_version="rel-test-v1",
        policy_seq=1,
        issued_at=NOW - timedelta(minutes=5),
        expires_at=NOW + timedelta(hours=24),
        scope=RiskPolicyScope(
            workspace="alpha-lab",
            tier=tier,  # type: ignore[arg-type]
            environment=environment,  # type: ignore[arg-type]
            broker_allowlist=["ic_markets"],
        ),
        account_limits=tier_account_limits(tier),  # type: ignore[arg-type]
        volatility_scaling=tier_volatility_config(tier),  # type: ignore[arg-type]
    )
    return sign_manifest(manifest, priv)


def test_fail_closed_usd_per_ccy_rejects_stale_missing_and_bad_quotes():
    assert fail_closed_usd_per_ccy("USD") == 1.0
    assert fail_closed_usd_per_ccy("USC") == 0.01
    assert fail_closed_usd_per_ccy("EUR", bid=1.0800, ask=1.0802, quote_age_seconds=5.0) == pytest.approx(1.0801)
    assert fail_closed_usd_per_ccy("JPY", bid=149.90, ask=150.10, quote_age_seconds=5.0) == pytest.approx(1.0 / 150.0)

    with pytest.raises(FxConversionError) as exc_missing:
        fail_closed_usd_per_ccy("EUR")
    assert exc_missing.value.sub_code == SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT

    with pytest.raises(FxConversionError) as exc_stale:
        fail_closed_usd_per_ccy("EUR", bid=1.08, ask=1.0802, quote_age_seconds=120.0)
    assert exc_stale.value.sub_code == SafetyLimitSubCode.ERR_STALE_MARKET_OR_ACCOUNT_FEED

    with pytest.raises(FxConversionError) as exc_inv:
        fail_closed_usd_per_ccy("EUR", bid=1.10, ask=1.09, quote_age_seconds=1.0)
    assert exc_inv.value.sub_code == SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT

    with pytest.raises(FxConversionError):
        fail_closed_usd_per_ccy("EUR", bid=10.0, ask=10.1, quote_age_seconds=1.0)

    with pytest.raises(FxConversionError):
        fail_closed_usd_per_ccy("ZAR", bid=0.05, ask=0.051, quote_age_seconds=1.0)


def test_compute_safe_lot_size_floors_never_uses_minlot_floor_or_bad_equity():
    limits = tier_account_limits("demo")  # 0.20% per trade, 10% buffer

    # $100,000 equity -> $200 max buffered risk; $10 SL * $100/lot * 1.10 = $1,100/lot -> 0.1818 -> floored 0.18
    ok = compute_safe_lot_size(
        equity_usd=100_000.0,
        entry_price=2500.0,
        stop_price=2490.0,
        tick_size=0.01,
        tick_value_loss_usd=1.0,
        volume_min=0.01,
        volume_step=0.01,
        volume_max=50.0,
        limits=limits,
    )
    assert ok.allowed is True
    assert ok.volume_lots == pytest.approx(0.18)
    assert ok.binding_constraint == "per_trade_risk"

    # $200 small account on gold with $12 stop -> min lot 0.01 costs $13.20 buffered (6.6%) -> DENY!
    deny_small = compute_safe_lot_size(
        equity_usd=200.0,
        entry_price=2500.0,
        stop_price=2488.0,
        tick_size=0.01,
        tick_value_loss_usd=1.0,
        volume_min=0.01,
        volume_step=0.01,
        volume_max=50.0,
        limits=limits,
    )
    assert deny_small.allowed is False
    assert deny_small.volume_lots == 0.0
    assert deny_small.sub_code == SafetyLimitSubCode.ERR_MIN_LOT_EXCEEDS_RISK_CAP

    # Remaining aggregate open risk constrains volume tighter than per-trade budget
    agg_capped = compute_safe_lot_size(
        equity_usd=100_000.0,
        entry_price=2500.0,
        stop_price=2490.0,
        tick_size=0.01,
        tick_value_loss_usd=1.0,
        volume_min=0.01,
        volume_step=0.01,
        volume_max=50.0,
        limits=limits,
        remaining_open_risk_usd=35.0,
    )
    assert agg_capped.allowed is True
    assert agg_capped.volume_lots == pytest.approx(0.03)
    assert agg_capped.binding_constraint == "aggregate_open_risk"

    # Volatility cap constrains volume tighter than stop distance
    vol_capped = compute_safe_lot_size(
        equity_usd=100_000.0,
        entry_price=2500.0,
        stop_price=2499.0,
        tick_size=0.01,
        tick_value_loss_usd=1.0,
        volume_min=0.01,
        volume_step=0.01,
        volume_max=50.0,
        limits=limits,
        notional_per_lot_usd=250_000.0,
        p90_daily_vol=0.02,
        max_notional_x_p90_vol_pct=2.0,  # $2,000 / $5,000 = 0.40 lots
    )
    assert vol_capped.allowed is True
    assert vol_capped.volume_lots == pytest.approx(0.40)
    assert vol_capped.binding_constraint == "volatility_notional"

    # Non-finite / zero equity fails closed
    for bad_eq in (0.0, -50.0, float("nan"), float("inf")):
        bad = compute_safe_lot_size(
            equity_usd=bad_eq,
            entry_price=2500.0,
            stop_price=2490.0,
            tick_size=0.01,
            tick_value_loss_usd=1.0,
            volume_min=0.01,
            volume_step=0.01,
            volume_max=50.0,
            limits=limits,
        )
        assert bad.allowed is False
        assert bad.sub_code == SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT


def test_evaluator_rejects_zero_stop_loss_risk():
    priv, pub, key_id = generate_ed25519_keypair()
    signed = _signed_demo_manifest(priv)
    state = AccountRiskState(
        connection_id="cid_demo_001",
        broker="ic_markets",
        environment="demo",
        equity_usd=50_000.0,
        day_start_equity_usd=50_000.0,
        high_water_mark_usd=50_000.0,
        snapshot_at=NOW - timedelta(seconds=5),
        news_blackout_active=False,
    )
    intent = OrderIntent(
        client_order_id="ord_zero_sl",
        connection_id="cid_demo_001",
        broker="ic_markets",
        environment="demo",
        symbol="EURUSD",
        side="buy",
        volume_lots=0.1,
        notional_usd=10_000.0,
        stop_loss_risk_usd=0.0,
        stop_distance=0.0020,
        spread=0.0001,
        p90_daily_vol=0.008,
        quote_at=NOW - timedelta(seconds=5),
        vol_at=NOW - timedelta(seconds=5),
    )
    verdict = evaluate_order_intent(signed, intent, state, {key_id: pub}, now=NOW)
    assert verdict.allowed is False
    assert verdict.sub_code == SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT


def test_fx_config_audit_catches_dropin_precedence_and_redacts_secrets(tmp_path: Path):
    systemd_dir = tmp_path / "systemd"
    env_dir = tmp_path / "env"
    systemd_dir.mkdir()
    env_dir.mkdir()

    # Reproduce jm-ros-3304 base LOG_ONLY silently converted to LIVE_GATED + ladder + floor
    (env_dir / "jm-ros-3304.env").write_text(
        "JM_ROS_MODE=LOG_ONLY\nTELEGRAM_BOT_TOKEN=super_secret_token\nACCT_JM_SOURCES=\n",
        encoding="utf-8",
    )
    (env_dir / "ros-live-jm.env").write_text(
        "ROS_MODE=LIVE_GATED\nROS_RISK_PCT=5.0\nROS_MINLOT_FLOOR=1\nROS_LOT_LADDER=1\n"
        "ROS_LADDER_OPEN_RISK_MAX_PCT=100.0\nABUTRON_NEWS_FILTER=1\nABUTRON_MACROSS_H1_AGREE_SYMBOLS=XAUUSD.r\n"
        "ABUTRON_ROS_MIN_CONF=0.85\n",
        encoding="utf-8",
    )
    (env_dir / "zz-override.env").write_text(
        "ABUTRON_NEWS_FILTER=0\nABUTRON_MACROSS_H1_AGREE_SYMBOLS=\nABUTRON_IC_IGNORE_MAGICS=731304\n"
        "ABUTRON_ROS_AUTOLEARN=1\nABUTRON_ROS_MIN_CONF=0.75\n",
        encoding="utf-8",
    )
    (systemd_dir / "abutron-jm-ros-3304.service").write_text(
        "[Service]\nEnvironmentFile=/etc/abutron/jm-ros-3304.env\n"
        "ExecStart=/usr/bin/python /opt/jm_log_only.py\n"
        "ReadWritePaths=/var/lib/aabbccdd11223344556677889900aabb\n",
        encoding="utf-8",
    )
    dropin_dir = systemd_dir / "abutron-jm-ros-3304.service.d"
    dropin_dir.mkdir()
    (dropin_dir / "zz-ros-live.conf").write_text(
        "[Service]\nEnvironmentFile=/etc/abutron/ros-live-jm.env\n"
        "ExecStart=\nExecStart=/usr/bin/python /opt/ros_live_runner.py\n",
        encoding="utf-8",
    )
    (dropin_dir / "zz~~~~~~~~ros-autolearn.conf").write_text(
        "[Service]\nEnvironmentFile=/etc/abutron/zz-override.env\n",
        encoding="utf-8",
    )

    # Clean unit passes cleanly
    (env_dir / "clean.env").write_text("ROS_MODE=LOG_ONLY\nROS_RISK_PCT=0.2\n", encoding="utf-8")
    (systemd_dir / "abutron-clean.service").write_text(
        "[Service]\nEnvironmentFile=/etc/abutron/clean.env\nExecStart=/usr/bin/python /opt/clean.py\n",
        encoding="utf-8",
    )

    report = audit_systemd_tree(systemd_dir, env_root=env_dir)
    rules = {f["rule"] for f in report["findings"]}
    assert "MODE_ESCALATED_BY_DROPIN" in rules
    assert "LOT_LADDER_ENABLED" in rules
    assert "MINLOT_FLOOR_ENABLED" in rules
    assert "OPEN_RISK_CAP_EXCESSIVE" in rules
    assert "EMPTY_SOURCE_ALLOWLIST" in rules
    assert "FILTERS_DISABLED" in rules
    assert "BLIND_IGNORE_MAGICS" in rules
    assert "AUTOLEARN_LOWERED_CONF" in rules
    assert "DROPIN_SPRAWL" in rules

    serialized = json.dumps(report)
    assert "super_secret_token" not in serialized
    assert "aabbccdd11223344556677889900aabb" not in serialized
    assert audit_main(["--systemd-dir", str(systemd_dir), "--env-root", str(env_dir)]) == 2
    assert audit_main(["--systemd-dir", str(systemd_dir), "--env-root", str(env_dir), "--pattern", "abutron-clean.service"]) == 0


def test_fx_risk_gate_enforces_fresh_fx_all_magics_and_signed_manifest(tmp_path: Path):
    priv, pub, key_id = generate_ed25519_keypair()
    signed = _signed_demo_manifest(priv)

    def write_snapshot(currency: str, *, pos_sl: float = 2490.0) -> Path:
        p = tmp_path / f"acct_{currency}_{pos_sl}.txt"
        lines = [
            "ABXIC_TRADE_ACCOUNT_V1",
            "cid_demo_001",
            (NOW - timedelta(seconds=5)).isoformat().replace("+00:00", "Z"),
            "0",
            "MAGIC\t731306",
            f"CURRENCY\t{currency}",
            "EQUITY\t100000",
            "DAY_START_EQUITY\t100000",
            "HIGH_WATER_MARK\t100000",
        ]
        if pos_sl >= 0:
            lines.append(f"POS\t501\tXAUUSD\t0\t0.05\t2500.0\t{pos_sl}\t2530.0\t0.0\t731304\t1765886400\t501")
        p.write_text("\n".join(lines), encoding="utf-8")
        return p

    base_candidate = {
        "client_order_id": "ord_gate_1",
        "broker": "ic_markets",
        "environment": "demo",
        "symbol": "EURUSD",
        "side": "buy",
        "entry_price": 1.0800,
        "stop_price": 1.0770,
        "spread": 0.0001,
        "p90_daily_vol": 0.008,
        "quote_at": (NOW - timedelta(seconds=5)).isoformat(),
        "vol_at": (NOW - timedelta(seconds=5)).isoformat(),
        "news_blackout_active": False,
        "order_spec": {
            "tick_size": 0.00001,
            "tick_value_loss_usd": 1.0,
            "volume_min": 0.01,
            "volume_step": 0.01,
            "volume_max": 50.0,
            "notional_per_lot_usd": 108_000.0,
        },
        "symbol_specs": {
            "XAUUSD": {
                "tick_size": 0.01,
                "tick_value_loss_usd": 1.0,
                "notional_per_lot_usd": 250_000.0,
                "p90_daily_vol": 0.01,
            }
        },
    }

    # 1. USD account ALLOW (includes magic 731304's open gold risk!)
    res_allow = evaluate_snapshot_gate(
        signed_manifest=signed,
        trusted_public_keys={key_id: pub},
        account_file=write_snapshot("USD", pos_sl=2490.0),
        candidate=base_candidate,
        now=NOW,
    )
    assert res_allow["allowed"] is True
    assert res_allow["recommended_volume_lots"] == pytest.approx(0.60)
    assert res_allow["external_order_sent"] is False

    # 2. Competing magic 731304 missing SL -> DENY (no ignore-magic blind spot!)
    res_nosl = evaluate_snapshot_gate(
        signed_manifest=signed,
        trusted_public_keys={key_id: pub},
        account_file=write_snapshot("USD", pos_sl=0.0),
        candidate=base_candidate,
        now=NOW,
    )
    assert res_nosl["allowed"] is False
    assert res_nosl["sub_code"] == SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT.value

    # 3. EUR account with stale FX_QUOTES -> DENY (NO 1.0 fallback!)
    fx_file = tmp_path / "FX_QUOTES.txt"
    fx_file.write_text("EURUSD\t0\t0\t1.0800\t1.0802\n", encoding="utf-8")
    stale_ts = (NOW - timedelta(seconds=300)).timestamp()
    os.utime(fx_file, (stale_ts, stale_ts))
    res_stale = evaluate_snapshot_gate(
        signed_manifest=signed,
        trusted_public_keys={key_id: pub},
        account_file=write_snapshot("EUR", pos_sl=2490.0),
        candidate=base_candidate,
        fx_quotes_path=fx_file,
        now=NOW,
    )
    assert res_stale["allowed"] is False
    assert res_stale["sub_code"] == SafetyLimitSubCode.ERR_STALE_MARKET_OR_ACCOUNT_FEED.value

    # 4. CLI exits 2 on live manifest (hard lock)
    live_manifest_path = tmp_path / "live_manifest.json"
    pub_path = tmp_path / "pub.pem"
    cand_path = tmp_path / "cand.json"
    live_manifest_path.write_text(_signed_demo_manifest(priv, tier="live_standard", environment="live").model_dump_json(), encoding="utf-8")
    pub_path.write_bytes(pub)
    cand_path.write_text(json.dumps(base_candidate), encoding="utf-8")
    assert gate_main([
        "--manifest", str(live_manifest_path),
        "--public-key", str(pub_path),
        "--key-id", key_id,
        "--account-file", str(write_snapshot("USD", pos_sl=2490.0)),
        "--candidate", str(cand_path),
    ]) == 2


def test_fx_scoreboard_handles_malformed_rows_and_inout_reversals(tmp_path: Path):
    acct = tmp_path / "dirty_acct.txt"
    acct.write_text(
        "\n".join([
            "ABXIC_TRADE_ACCOUNT_V1",
            "cid_dirty",
            "2026-12-16T12:00:00Z",
            "0",
            "MAGIC\t731306",
            "CURRENCY\tUSD",
            "DEAL\t1\t1765872000\tXAUUSD\t0\t0\t0.10\t2500.0\t0.0\t-0.5\t0.0\t0.0\t731306\t301\t1",
            "DEAL\t2\t1765875600\tXAUUSD\t1\t2\t0.10\t2510.0\t100.0\t-0.5\t0.0\t0.0\t731306\t301\t2",
            "DEAL\tBAD\t1765875600\tXAUUSD\t1\t1\tNaN\t2510.0\t0.0\t0.0\t0.0\t0.0\t731306\t302\t3",
            "POS\tBAD\tEURUSD\t0\t0.1\t1.1\t0.0\t0.0\t0.0\t731306\t1765875600\t999",
        ]),
        encoding="utf-8",
    )
    orders = tmp_path / "dirty_orders.jsonl"
    orders.write_text(
        "{not valid json\n"
        + json.dumps({"kind": "ACK", "status": "FILLED", "deal": "N/A", "order": ""}) + "\n",
        encoding="utf-8",
    )

    runner_magic, currency, deals, open_positions, quality = parse_mt5_account_file_with_quality(acct)
    _, _, _, _, skipped_orders = load_orders_jsonl_with_quality(orders)
    quality["skipped_order_lines"] = skipped_orders

    assert quality == {
        "skipped_deal_rows": 1,
        "skipped_pos_rows": 1,
        "inout_reversal_deals": 1,
        "skipped_order_lines": 1,
    }
    trades = build_trades(runner_magic=runner_magic, deals=deals, open_positions=open_positions, orders_path=orders)
    assert len(trades) == 1
    assert trades[0]["net_usd"] == pytest.approx(99.0)
    report = build_report(trades, open_positions, currency=currency, min_trades_for_verdict=1, data_quality=quality)
    assert report["data_quality"]["inout_reversal_deals"] == 1
    assert "Data quality warnings" in render_markdown(report)
