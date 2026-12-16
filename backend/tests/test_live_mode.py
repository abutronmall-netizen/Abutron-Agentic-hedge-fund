from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from abutron_risk_core import (
    RiskPolicyManifest,
    RiskPolicyScope,
    SafetyLimitSubCode,
    SignedRiskPolicyManifest,
    generate_ed25519_keypair,
    sign_manifest,
    tier_account_limits,
    tier_volatility_config,
)
from app.audit import verify_audit_chain
from app.config import settings
from app.models import AuditEvent
from app.services import broker as broker_service
from app.services import fx_risk as fx_risk_service
from app.services.brokers.base import (
    BrokerAccountSnapshot,
    BrokerConnectionConfig,
    BrokerError,
    BrokerExecutionResult,
    BrokerOrderRequest,
    BrokerValidation,
)
from app.services.brokers.ctrader import CTraderAdapter
from app.services.brokers.mt5 import MT5Adapter
from scripts.fx_config_audit import main as audit_main
from scripts.fx_risk_gate import evaluate_snapshot_gate
from scripts.fx_risk_gate import main as gate_main
from scripts.fx_sign_manifest import main as sign_main

NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)


def _write_live_snapshot(tmp_path: Path, cid: str = "aabbccdd11223344556677889900aabb", currency: str = "USD", equity: float = 10_000.0) -> Path:
    p = tmp_path / f"live_{cid[:8]}_{currency}.txt"
    p.write_text(
        "\n".join([
            "ABXIC_TRADE_ACCOUNT_V1",
            cid,
            (NOW - timedelta(seconds=5)).isoformat().replace("+00:00", "Z"),
            "0",
            "MAGIC\t731306",
            f"CURRENCY\t{currency}",
            f"EQUITY\t{equity}",
            f"DAY_START_EQUITY\t{equity}",
            f"HIGH_WATER_MARK\t{equity}",
        ]),
        encoding="utf-8",
    )
    return p


def _live_candidate() -> dict:
    return {
        "client_order_id": "live_ord_001",
        "broker": "justmarkets",
        "environment": "live",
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
    }


def _signed_live_manifest(priv: bytes, *, tier: str = "live_standard", cids: list[str] | None = None) -> SignedRiskPolicyManifest:
    return sign_manifest(
        RiskPolicyManifest(
            policy_version=f"jm-{tier}-v1",
            policy_seq=1,
            issued_at=NOW - timedelta(minutes=5),
            expires_at=NOW + timedelta(hours=24),
            scope=RiskPolicyScope(
                workspace="abutron-prod",
                tier=tier,  # type: ignore[arg-type]
                environment="live",
                broker_allowlist=["justmarkets"],
                connection_ids=cids if cids is not None else ["aabbccdd11223344556677889900aabb"],
            ),
            account_limits=tier_account_limits(tier),  # type: ignore[arg-type]
            volatility_scaling=tier_volatility_config(tier),  # type: ignore[arg-type]
        ),
        priv,
    )


def test_cli_live_gate_and_shadow_gold_diagnostic(tmp_path: Path, capsys):
    priv, pub, key_id = generate_ed25519_keypair()
    cid = "aabbccdd11223344556677889900aabb"
    allow_file = tmp_path / "justmarkets-live-trading.allow"
    allow_file.write_text(f"# approved live accounts\n{cid}\n", encoding="utf-8")

    # Enforce mode on live_standard ($10k): 0.04 lots ALLOWED
    snap_std = _write_live_snapshot(tmp_path, cid=cid, currency="USD", equity=10_000.0)
    signed_std = _signed_live_manifest(priv, tier="live_standard")
    res_std = evaluate_snapshot_gate(
        signed_manifest=signed_std,
        trusted_public_keys={key_id: pub},
        account_file=snap_std,
        candidate=_live_candidate(),
        allow_live=True,
        live_allow_file=allow_file,
        now=NOW,
    )
    assert res_std["allowed"] is True
    assert res_std["recommended_volume_lots"] == pytest.approx(0.04)

    # All 4 CLI live gates remain fail-closed
    r1 = evaluate_snapshot_gate(
        signed_manifest=signed_std, trusted_public_keys={key_id: pub}, account_file=snap_std,
        candidate=_live_candidate(), allow_live=False, live_allow_file=allow_file, now=NOW,
    )
    assert r1["allowed"] is False and r1["sub_code"] == SafetyLimitSubCode.ERR_LIVE_ROUTING_LOCKED.value
    r2 = evaluate_snapshot_gate(
        signed_manifest=_signed_live_manifest(priv, cids=[]), trusted_public_keys={key_id: pub},
        account_file=snap_std, candidate=_live_candidate(), allow_live=True, live_allow_file=allow_file, now=NOW,
    )
    assert r2["allowed"] is False and r2["sub_code"] == SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH.value

    # Shadow mode on $1,000 demo account buying 0.01 gold with $20 SL -> WOULD_DENY, exit 0, reports $11k equity needed!
    manifest_path = tmp_path / "demo_manifest.json"
    pub_path = tmp_path / "pub.pem"
    cand_path = tmp_path / "gold_cand.json"
    now_iso = (datetime.now(timezone.utc) - timedelta(seconds=2)).isoformat()
    demo_manifest = sign_manifest(
        RiskPolicyManifest(
            policy_version="demo-shadow-v1",
            policy_seq=1,
            issued_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
            scope=RiskPolicyScope(workspace="alpha-lab", tier="demo", environment="demo", broker_allowlist=["ic_markets"]),
            account_limits=tier_account_limits("demo"),  # 0.20% per trade, 10% buffer
            volatility_scaling=tier_volatility_config("demo"),
        ),
        priv,
    )
    manifest_path.write_text(demo_manifest.model_dump_json(), encoding="utf-8")
    pub_path.write_bytes(pub)
    gold_snap = tmp_path / "gold_acct.txt"
    gold_snap.write_text(
        "\n".join([
            "ABXIC_TRADE_ACCOUNT_V1", cid, now_iso.replace("+00:00", "Z"), "0",
            "MAGIC\t731306", "CURRENCY\tUSD",
            "EQUITY\t1000", "DAY_START_EQUITY\t1000", "HIGH_WATER_MARK\t1000",
        ]),
        encoding="utf-8",
    )
    cand_path.write_text(json.dumps({
        "client_order_id": "gold_shadow_1",
        "broker": "ic_markets",
        "environment": "demo",
        "symbol": "XAUUSD",
        "side": "buy",
        "entry_price": 2650.0,
        "stop_price": 2630.0,  # $20 SL -> $22 buffered @ 0.01 lot -> needs $11,000 @ 0.20%
        "spread": 0.30,
        "p90_daily_vol": 0.015,
        "quote_at": now_iso,
        "vol_at": now_iso,
        "news_blackout_active": False,
        "order_spec": {
            "tick_size": 0.01,
            "tick_value_loss_usd": 1.0,
            "volume_min": 0.01,
            "volume_step": 0.01,
            "volume_max": 50.0,
            "notional_per_lot_usd": 265_000.0,
        },
    }), encoding="utf-8")
    assert gate_main([
        "--manifest", str(manifest_path), "--public-key", str(pub_path), "--key-id", key_id,
        "--account-file", str(gold_snap), "--candidate", str(cand_path), "--mode", "shadow",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "shadow"
    assert payload["enforced"] is False
    assert payload["would_block"] is True
    assert payload["decision"] == "WOULD_DENY"
    assert payload["required_equity_usd_for_min_lot"] == pytest.approx(11_000.0)


def test_offline_manifest_signer_cli_enforces_live_constraints(tmp_path: Path):
    priv_path = tmp_path / "keys" / "priv.pem"
    pub_path = tmp_path / "keys" / "pub.pem"
    manifest_path = tmp_path / "live_manifest.json"
    cid = "aabbccdd11223344556677889900aabb"

    assert sign_main(["keygen", "--private-out", str(priv_path), "--public-out", str(pub_path)]) == 0
    assert (priv_path.stat().st_mode & 0o777) == 0o600

    with pytest.raises(SystemExit):
        sign_main([
            "sign", "--private-key", str(priv_path), "--workspace", "prod", "--tier", "live_standard",
            "--environment", "live", "--broker", "justmarkets", "--policy-seq", "1", "--out", str(manifest_path),
        ])

    assert sign_main([
        "sign", "--private-key", str(priv_path), "--workspace", "prod", "--tier", "live_standard",
        "--environment", "live", "--broker", "justmarkets", "--connection-id", cid,
        "--policy-seq", "1", "--out", str(manifest_path),
    ]) == 0


def test_clean_capped_live_systemd_config_passes_audit(tmp_path: Path):
    systemd_dir = tmp_path / "systemd"
    env_dir = tmp_path / "env"
    systemd_dir.mkdir()
    env_dir.mkdir()
    (env_dir / "jm-live.env").write_text(
        "ROS_MODE=LIVE_GATED\nROS_RISK_PCT=0.15\nROS_LOT_LADDER=0\nROS_MINLOT_FLOOR=0\n"
        "ABUTRON_NEWS_FILTER=1\nABUTRON_ROS_NO_FILTERS=0\nACCT_JM_SOURCES=eddi\n",
        encoding="utf-8",
    )
    (systemd_dir / "abutron-jm-live.service").write_text(
        "[Service]\nEnvironmentFile=/etc/abutron/jm-live.env\nExecStart=/usr/bin/python /opt/ros_live_runner.py\n",
        encoding="utf-8",
    )
    assert audit_main(["--systemd-dir", str(systemd_dir), "--env-root", str(env_dir), "--fail-on", "medium"]) == 0


def test_adapter_and_schema_require_protective_stop_loss(monkeypatch):
    from app.services.brokers.ctrader import OfficialCTraderTransport

    # MT5 rejects missing and wrong-side SL before order_send
    class StopFakeMT5:
        TRADE_ACTION_DEAL = 1
        ORDER_TYPE_BUY = 0
        ORDER_TYPE_SELL = 1
        ORDER_TIME_GTC = 0
        ORDER_FILLING_FOK = 0
        TRADE_RETCODE_DONE = 10009
        ACCOUNT_TRADE_MODE_DEMO = 0

        def initialize(self, **_kw):
            return True

        def login(self, **_kw):
            return True

        def shutdown(self):
            return None

        def terminal_info(self):
            return SimpleNamespace(connected=True)

        def account_info(self):
            return SimpleNamespace(login=123, trade_mode=0, server="Demo", currency="USD", balance=10_000.0)

        def symbol_select(self, _sym, _flag):
            return True

        def symbol_info(self, _sym):
            return SimpleNamespace(volume_min=0.01, volume_max=10.0, volume_step=0.01, trade_contract_size=100_000.0, filling_mode=1)

        def symbol_info_tick(self, _sym):
            return SimpleNamespace(bid=1.1000, ask=1.1002)

        def order_check(self, _req):
            return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE, comment="ok", margin=10.0)

        def orders_get(self):
            return []

        def history_orders_get(self):
            return []

        def order_send(self, _req):
            raise AssertionError("Must not send order without valid SL")

    cfg = BrokerConnectionConfig(
        id="b1", workspace="w1", alias="MT5 Demo", broker="ic_markets",
        platform="mt5", environment="demo", server="Demo", credential_secret_ref="TEST_SL",
    )
    adapter = MT5Adapter(cfg, {"LOGIN": "123", "PASSWORD": "pw", "SERVER": "Demo"}, module=StopFakeMT5())
    with pytest.raises(BrokerError, match="stop_loss"):
        adapter.validate_order(BrokerOrderRequest(client_order_id="sl-miss-01", symbol="EURUSD", side="buy", volume_lots=0.01))
    with pytest.raises(BrokerError, match="strictly below"):
        adapter.validate_order(BrokerOrderRequest(client_order_id="sl-bad-01", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.1050))

    # cTrader transport carries relativeStopLoss on submit_market_order
    captured: list = []

    bar_minutes = [int(datetime.now(timezone.utc).timestamp() // 60)]

    class FakeClient:
        async def send(self, req, responseTimeoutInSeconds=10):
            captured.append(req)
            name = type(req).__name__
            if name == "ProtoOASymbolsListReq":
                return SimpleNamespace(payloadType=2115, symbol=[SimpleNamespace(symbolId=1, symbolName="EURUSD", enabled=True)])
            if name == "ProtoOASymbolByIdReq":
                return SimpleNamespace(payloadType=2117, symbol=[SimpleNamespace(lotSize=100_000, minVolume=1000, maxVolume=1_000_000, stepVolume=1000, digits=5)])
            if name == "ProtoOAGetTrendbarsReq":
                return SimpleNamespace(payloadType=2138, trendbar=[SimpleNamespace(low=110_000, deltaClose=0, utcTimestampInMinutes=bar_minutes[0])])
            if name == "ProtoOANewOrderReq":
                return SimpleNamespace(payloadType=2126, executionType=2, order=SimpleNamespace(orderId=99))
            return SimpleNamespace(payloadType=2125, order=[])

    class FakeProtobuf:
        @staticmethod
        def extract(msg):
            return msg

    def mk(name):
        return type(name, (), {"__init__": lambda self, **kw: self.__dict__.update(kw)})

    ct_cfg = BrokerConnectionConfig(
        id="c1", workspace="w1", alias="CT Demo", broker="fp_markets",
        platform="ctrader", environment="demo", server="", credential_secret_ref="TEST_CT",
    )
    transport = OfficialCTraderTransport(ct_cfg, {"CLIENT_ID": "a", "CLIENT_SECRET": "b", "ACCESS_TOKEN": "c", "ACCOUNT_ID": "1"})
    transport._run = lambda coro, outcome_unknown=False: __import__("asyncio").run(coro)  # type: ignore[method-assign]
    transport._find_order = lambda *_args: __import__("asyncio").sleep(0)  # type: ignore[method-assign]
    import sys
    fake_models = SimpleNamespace(
        ProtoOAOrderType=SimpleNamespace(MARKET=1),
        ProtoOATradeSide=SimpleNamespace(BUY=1, SELL=2),
        ProtoOATimeInForce=SimpleNamespace(IMMEDIATE_OR_CANCEL=3),
        ProtoOAExecutionType=SimpleNamespace(
            ORDER_ACCEPTED=2, ORDER_FILLED=3, ORDER_PARTIAL_FILL=4,
            ORDER_CANCELLED=5, ORDER_EXPIRED=6, ORDER_REJECTED=7,
        ),
    )
    fake_pb2 = SimpleNamespace(**{n: mk(n) for n in ("ProtoOASymbolsListReq", "ProtoOASymbolByIdReq", "ProtoOAGetTrendbarsReq", "ProtoOANewOrderReq")})

    def fake_session(operation):
        return operation(FakeClient(), FakeProtobuf, fake_pb2, 1)

    transport._session = fake_session  # type: ignore[method-assign]
    monkeypatch.setitem(sys.modules, "ctrader_open_api", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "ctrader_open_api.messages", SimpleNamespace(OpenApiModelMessages_pb2=fake_models))
    ct_adapter = CTraderAdapter(ct_cfg, {}, transport=transport)
    with pytest.raises(BrokerError, match="stop_loss"):
        ct_adapter.submit_market_order(BrokerOrderRequest(client_order_id="ct-sl-miss", symbol="EURUSD", side="buy", volume_lots=0.01))
    with pytest.raises(BrokerError, match="strictly below"):
        ct_adapter.submit_market_order(BrokerOrderRequest(client_order_id="ct-sl-bad", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.1050))
    # Stale trend bar (> 15m old) rejected before computing relativeStopLoss
    bar_minutes[0] = int((datetime.now(timezone.utc) - timedelta(minutes=20)).timestamp() // 60)
    with pytest.raises(BrokerError, match="15 minutes old"):
        ct_adapter.submit_market_order(BrokerOrderRequest(client_order_id="ct-sl-stale", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0950))
    bar_minutes[0] = int(datetime.now(timezone.utc).timestamp() // 60)
    ct_val = ct_adapter.validate_order(
        BrokerOrderRequest(client_order_id="ct-val-0001", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0950)
    )
    assert ct_val.metadata["quoteAt"] == datetime.fromtimestamp(bar_minutes[0] * 60, tz=timezone.utc).isoformat()
    res = ct_adapter.submit_market_order(
        BrokerOrderRequest(client_order_id="ct-sl-0001", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0950)
    )
    assert res.status == "accepted"
    new_order = next(r for r in captured if type(r).__name__ == "ProtoOANewOrderReq")
    assert new_order.relativeStopLoss == 500


def _write_telemetry(path: Path, *, news_blackout: bool = False, news_age_s: int = 5, p90_vol: float = 0.008, vol_age_s: int = 5, account_id: str = "9839", include_account: bool = True, open_positions: list | None = None, day_start: float = 10_000.0, hwm: float = 10_000.0, net_cash_flows: float = 0.0, equity_usd: float | None = None) -> None:
    now = datetime.now(timezone.utc)
    payload: dict = {
        "news_blackout_active": news_blackout,
        "news_reason": "FOMC window" if news_blackout else None,
        "news_at": (now - timedelta(seconds=news_age_s)).isoformat(),
        "symbols": {
            "EURUSD": {
                "p90_daily_vol": p90_vol,
                "vol_at": (now - timedelta(seconds=vol_age_s)).isoformat(),
            },
        },
        "accounts": {},
    }
    if include_account:
        acct: dict = {
            "day_start_equity_usd": day_start,
            "high_water_mark_usd": hwm,
            "net_cash_flows_today_usd": net_cash_flows,
        }
        if equity_usd is not None:
            acct["equity_usd"] = equity_usd
        if open_positions is not None:
            acct["open_positions"] = open_positions
        payload["accounts"][account_id] = acct
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_mt5_computes_d1_p90_vol_and_reads_open_positions():
    class TelemetryMT5:
        TRADE_ACTION_DEAL = 1
        ORDER_TYPE_BUY = 0
        ORDER_TYPE_SELL = 1
        ORDER_TIME_GTC = 0
        ORDER_FILLING_FOK = 0
        TRADE_RETCODE_DONE = 10009
        ACCOUNT_TRADE_MODE_DEMO = 0
        TIMEFRAME_D1 = 16408

        def initialize(self, **_kw): return True
        def shutdown(self): return None
        def terminal_info(self): return SimpleNamespace(connected=True)
        def account_info(self): return SimpleNamespace(login=123, trade_mode=0, server="Demo", currency="USD", balance=9_500.0, equity=10_000.0, margin_free=9_800.0)
        def symbol_select(self, _sym, _flag): return True
        def symbol_info(self, _sym): return SimpleNamespace(volume_min=0.01, volume_max=10.0, volume_step=0.01, trade_contract_size=100_000.0, filling_mode=1)
        def order_check(self, _req): return SimpleNamespace(retcode=0, comment="ok", margin=10.0)

        def copy_rates_from_pos(self, _sym, _tf, _start, count):
            base_ts = int(datetime.now(timezone.utc).timestamp()) + 7200
            return [{"time": base_ts - (count - i) * 86400, "high": 1.085, "low": 1.075, "close": 1.080} for i in range(count)]

        def symbol_info_tick(self, _sym): return SimpleNamespace(bid=1.0799, ask=1.0801, time=int(datetime.now(timezone.utc).timestamp()) + 7200)

        def positions_get(self):
            return [SimpleNamespace(symbol="XAUUSD.r", volume=0.01, price_open=2650.0, sl=2630.0, type=0, magic=731306)]

        def orders_get(self):
            return [SimpleNamespace(symbol="EURUSD.r", volume_current=0.01, volume_initial=0.01, price_open=1.075, sl=1.072, type=2, magic=731306)]

    cfg = BrokerConnectionConfig(
        id="b-tel", workspace="w1", alias="MT5 Tel", broker="ic_markets",
        platform="mt5", environment="demo", server="Demo", credential_secret_ref="TEST_TEL",
    )
    adapter = MT5Adapter(cfg, {"LOGIN": "123", "PASSWORD": "pw", "SERVER": "Demo", "SERVER_UTC_OFFSET_SECONDS": "7200"}, module=TelemetryMT5())
    snap = adapter.check_connection()
    assert snap.metadata["equity"] == pytest.approx(10_000.0)
    assert snap.metadata["marginFree"] == pytest.approx(9_800.0)
    val = adapter.validate_order(BrokerOrderRequest(client_order_id="tel-01", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0770))
    assert val.metadata["p90DailyVol"] == pytest.approx(0.01 / 1.080, rel=1e-4)
    assert val.metadata["quoteTimestampBasis"] == "utc-adjusted"
    assert abs((datetime.fromisoformat(val.metadata["quoteAt"]) - datetime.now(timezone.utc)).total_seconds()) < 10
    assert len(val.metadata["openPositions"]) == 1
    assert val.metadata["openPositions"][0]["stop_risk_usd"] == pytest.approx(20.0 * 100_000.0 * 0.01)  # normalized XAUUSD.r!
    assert len(val.metadata["pendingOrders"]) == 1
    assert val.metadata["pendingOrders"][0]["kind"] == "pending"

    # Negative UTC offset must be rejected (cannot push a 3-hour-old price forward to look fresh!)
    bad_adapter = MT5Adapter(cfg, {"LOGIN": "123", "PASSWORD": "pw", "SERVER": "Demo", "SERVER_UTC_OFFSET_SECONDS": "-10800"}, module=TelemetryMT5())
    with pytest.raises(BrokerError, match="SERVER_UTC_OFFSET_SECONDS"):
        bad_adapter.validate_order(BrokerOrderRequest(client_order_id="tel-neg-off", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0770))

    # positions_get() returning None must set openPositionsUnknown=True
    class NoPosMT5(TelemetryMT5):
        def positions_get(self):
            return None

    unk_val = MT5Adapter(cfg, {"LOGIN": "123", "PASSWORD": "pw", "SERVER": "Demo"}, module=NoPosMT5()).validate_order(
        BrokerOrderRequest(client_order_id="tel-nopos", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0770)
    )
    assert unk_val.metadata["openPositionsUnknown"] is True
    assert "openPositions" not in unk_val.metadata

    # Blank SERVER_UTC_OFFSET_SECONDS must be rejected on live MT5 accounts
    class LiveOffsetMT5(TelemetryMT5):
        ACCOUNT_TRADE_MODE_REAL = 2

        def account_info(self):
            return SimpleNamespace(login=123, trade_mode=2, server="Live", currency="USD", balance=10_000.0, equity=10_000.0, margin_free=9_800.0)

    live_cfg = BrokerConnectionConfig(
        id="b-live", workspace="w1", alias="MT5 Live", broker="justmarkets",
        platform="mt5", environment="live", server="Live", credential_secret_ref="TEST_LIVE_OFF",
        live_execution_authorized=True,
    )
    with pytest.raises(BrokerError, match="required for live MT5"):
        MT5Adapter(live_cfg, {"LOGIN": "123", "PASSWORD": "pw", "SERVER": "Live"}, module=LiveOffsetMT5()).validate_order(
            BrokerOrderRequest(client_order_id="live-no-off", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0770)
        )

    # Explicit SERVER_UTC_OFFSET_SECONDS="0" on a UTC live broker MUST be accepted (utc-adjusted, not assume-utc)
    utc_val = MT5Adapter(live_cfg, {"LOGIN": "123", "PASSWORD": "pw", "SERVER": "Live", "SERVER_UTC_OFFSET_SECONDS": "0"}, module=LiveOffsetMT5()).validate_order(
        BrokerOrderRequest(client_order_id="live-utc-zero", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0770)
    )
    assert utc_val.metadata["serverUtcOffsetSeconds"] == 0
    assert utc_val.metadata["serverUtcOffsetConfigured"] is True
    assert utc_val.metadata["quoteTimestampBasis"] == "utc-adjusted"
    assert utc_val.metadata["historyDealsUnknown"] is True

    # history_deals_get() recovers implied day-start balance after an early -$2,000 loss
    class DealHistMT5(TelemetryMT5):
        def account_info(self):
            return SimpleNamespace(login=123, trade_mode=0, server="Demo", currency="USD", balance=8_000.0, equity=8_000.0, margin_free=7_800.0)

        def history_deals_get(self, _start, _end):
            return [SimpleNamespace(type=0, profit=-2_000.0, swap=0.0, commission=0.0, fee=0.0)]

    hist_val = MT5Adapter(cfg, {"LOGIN": "123", "PASSWORD": "pw", "SERVER": "Demo", "SERVER_UTC_OFFSET_SECONDS": "7200"}, module=DealHistMT5()).validate_order(
        BrokerOrderRequest(client_order_id="tel-hist", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0770)
    )
    assert hist_val.metadata["historyDayStartBalance"] == pytest.approx(10_000.0)
    assert hist_val.metadata.get("historyDealsUnknown") is None

    # history_deals_get() returning None or balance deal lacking timestamp must flag historyDealsUnknown
    class BrokenHistMT5(TelemetryMT5):
        def history_deals_get(self, _start, _end):
            return None

    broken_val = MT5Adapter(cfg, {"LOGIN": "123", "PASSWORD": "pw", "SERVER": "Demo", "SERVER_UTC_OFFSET_SECONDS": "7200"}, module=BrokenHistMT5()).validate_order(
        BrokerOrderRequest(client_order_id="tel-hist-none", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0770)
    )
    assert broken_val.metadata["historyDealsUnknown"] is True

    class TimelessDepositMT5(TelemetryMT5):
        def account_info(self):
            return SimpleNamespace(login=123, trade_mode=0, server="Demo", currency="USD", balance=10_500.0, equity=10_500.0, margin_free=10_300.0)

        def history_deals_get(self, _start, _end):
            return [SimpleNamespace(type=2, profit=500.0, swap=0.0, commission=0.0, fee=0.0)]

    timeless_val = MT5Adapter(cfg, {"LOGIN": "123", "PASSWORD": "pw", "SERVER": "Demo", "SERVER_UTC_OFFSET_SECONDS": "7200"}, module=TimelessDepositMT5()).validate_order(
        BrokerOrderRequest(client_order_id="tel-dep-notime", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0770)
    )
    assert timeless_val.metadata["historyDealsUnknown"] is True

    # Deposit deal with valid timestamp emits historyBalanceDeals in UTC
    now_ts = datetime.now(timezone.utc).timestamp()

    class DepositHistMT5(TelemetryMT5):
        def account_info(self):
            return SimpleNamespace(login=123, trade_mode=0, server="Demo", currency="USD", balance=10_500.0, equity=10_500.0, margin_free=10_300.0)

        def history_deals_get(self, _start, _end):
            return [SimpleNamespace(type=2, time=now_ts + 7200 - 300, profit=500.0, swap=0.0, commission=0.0, fee=0.0)]

    dep_val = MT5Adapter(cfg, {"LOGIN": "123", "PASSWORD": "pw", "SERVER": "Demo", "SERVER_UTC_OFFSET_SECONDS": "7200"}, module=DepositHistMT5()).validate_order(
        BrokerOrderRequest(client_order_id="tel-dep-ok", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.0770)
    )
    assert dep_val.metadata["historyDayStartBalance"] == pytest.approx(10_000.0)
    assert dep_val.metadata["historyNetCashFlowsToday"] == pytest.approx(500.0)
    assert len(dep_val.metadata["historyBalanceDeals"]) == 1
    assert dep_val.metadata["historyBalanceDeals"][0]["amount"] == pytest.approx(500.0)


def test_control_plane_live_always_enforces_kill_switch_required_and_telemetry_approves(client, tmp_path: Path, monkeypatch):
    class LiveFakeAdapter:
        def __init__(self):
            self.submit_calls = 0
            self.equity = 10_000.0
            self.balance = 9_500.0
            self.send_quote_at = True
            self.open_positions: list[dict] | None = []
            self.pending_orders: list[dict] | None = []
            self.positions_unknown = False
            self.pending_unknown = False
            self.utc_offset: int | None = 0
            self.history_unknown = False
            self.history_day_start: float | None = None
            self.history_net_flows: float | None = None
            self.history_balance_deals: list[dict] | None = None

        def check_connection(self):
            return BrokerAccountSnapshot(
                account_id="9839",
                environment="live",
                broker_name="justmarkets",
                server="JustMarkets-Live",
                currency="USD",
                balance=self.balance,
                metadata={"equity": self.equity, "marginFree": self.equity - 200.0, "mock": True},
            )

        def validate_order(self, request):
            meta: dict = {"lotSize": 100_000, "volumeMin": 0.01, "contractSize": 100_000.0}
            if self.send_quote_at:
                meta["quoteAt"] = datetime.now(timezone.utc).isoformat()
            if self.utc_offset is not None:
                meta["serverUtcOffsetSeconds"] = self.utc_offset
            if self.positions_unknown:
                meta["openPositionsUnknown"] = True
            elif self.open_positions is not None:
                meta["openPositions"] = self.open_positions
            if self.pending_unknown:
                meta["pendingOrdersUnknown"] = True
            elif self.pending_orders is not None:
                meta["pendingOrders"] = self.pending_orders
            if self.history_unknown:
                meta["historyDealsUnknown"] = True
            if self.history_day_start is not None:
                meta["historyDayStartBalance"] = self.history_day_start
            if self.history_net_flows is not None:
                meta["historyNetCashFlowsToday"] = self.history_net_flows
            if self.history_balance_deals is not None:
                meta["historyBalanceDeals"] = self.history_balance_deals
            return BrokerValidation(
                symbol=request.symbol,
                bid=1.0799,
                ask=1.0801,
                reference_price=1.0801,
                estimated_notional=request.volume_lots * 108_010.0,
                notional_currency="USD",
                metadata=meta,
            )

        def submit_market_order(self, request):
            self.submit_calls += 1
            return BrokerExecutionResult(
                status="filled",
                broker_order_id="live-jm-1",
                broker_deal_id="deal-jm-1",
                execution_price=1.0801,
                executed_volume_lots=request.volume_lots,
                metadata={"mock": True},
            )

        def reconcile_order(self, request):
            return BrokerExecutionResult(status="filled", broker_order_id="live-jm-1")

    fx_risk_service.reset_ephemeral_keypair_for_tests()
    fake = LiveFakeAdapter()
    allow_file = tmp_path / "live-trading.allow"
    kill_file = tmp_path / "LIVE_KILL"
    telemetry_file = tmp_path / "telemetry.json"

    # 1. Fail-closed by default
    assert client.get("/api/v1/health").json()["liveTrading"] is False
    assert client.get("/api/v1/health").json()["liveRoutingLocked"] is True
    assert client.post("/api/v1/risk/fx/manifests", json={"tier": "live_standard", "environment": "live"}).status_code == 423

    created = client.post(
        "/api/v1/brokers/accounts",
        json={
            "alias": "JM Live 9839",
            "broker": "justmarkets",
            "platform": "mt5",
            "environment": "live",
            "server": "JustMarkets-Live",
            "credentialSecretRef": "TEST_JM_LIVE",
            "maxOrderVolumeLots": 1.0,
            "maxOrderNotional": 100_000,
            "maxDailyOrders": 10,
        },
    )
    assert created.status_code == 201
    account_id = created.json()["id"]
    monkeypatch.setattr(broker_service, "_adapter", lambda _account, live_authorized=False: fake)
    monkeypatch.setattr(broker_service, "missing_credential_keys", lambda _account: [])
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/check").status_code == 200
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/routing", json={"enabled": True}).status_code == 423

    allow_file.write_text("9839\n", encoding="utf-8")

    # 2. Blank BROKER_LIVE_KILL_FILE MUST fail closed (never skipped!)
    no_kill_settings = replace(
        settings,
        broker_live_execution_enabled=True,
        broker_live_confirm_phrase="ENABLE_LIVE_TRADING",
        broker_live_allow_file=str(allow_file),
        broker_live_kill_file="",
        fx_live_manifest_signing_enabled=True,
        fx_risk_enforcement_mode="shadow",
        fx_risk_telemetry_file=str(telemetry_file),
    )
    monkeypatch.setattr(broker_service, "settings", no_kill_settings)
    monkeypatch.setattr(fx_risk_service, "settings", no_kill_settings)
    assert client.get("/api/v1/health").json()["liveTrading"] is False
    assert client.get("/api/v1/health").json()["liveRoutingLocked"] is True

    # Wrong broker allowlist must NOT authorize justmarkets
    wrong_broker = client.post(
        "/api/v1/risk/fx/manifests",
        json={"tier": "live_standard", "environment": "live", "brokerAllowlist": ["ic_markets"], "connectionIds": ["9839"]},
    )
    assert wrong_broker.status_code == 201
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/routing", json={"enabled": True}).status_code == 423

    # Non-existent kill file parent directory MUST also fail closed
    bad_parent_settings = replace(no_kill_settings, broker_live_kill_file=str(tmp_path / "missing_dir" / "LIVE_KILL"))
    monkeypatch.setattr(broker_service, "settings", bad_parent_settings)
    monkeypatch.setattr(fx_risk_service, "settings", bad_parent_settings)
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/routing", json={"enabled": True}).status_code == 423

    # 3. Configure valid kill file path (absent) — NOTE fx_risk_enforcement_mode stays "shadow"
    #    to prove LIVE STILL ALWAYS ENFORCES fail-closed!
    live_settings = replace(no_kill_settings, broker_live_kill_file=str(kill_file))
    monkeypatch.setattr(broker_service, "settings", live_settings)
    monkeypatch.setattr(fx_risk_service, "settings", live_settings)
    assert client.get("/api/v1/health").json()["liveTrading"] is True
    assert client.get("/api/v1/health").json()["liveRoutingLocked"] is False

    # Re-issue matching pinned live manifest with justmarkets AFTER wrong_broker so seq is higher
    live_manifest = client.post(
        "/api/v1/risk/fx/manifests",
        json={"tier": "live_standard", "environment": "live", "brokerAllowlist": ["justmarkets"], "connectionIds": ["9839"]},
    )
    assert live_manifest.status_code == 201
    live_manifest_id = live_manifest.json()["id"]
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/routing", json={"enabled": True}).status_code == 200

    # 4. Missing telemetry file blocks live orders even when FX_RISK_ENFORCEMENT_MODE=shadow!
    missing_tel = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-notel-01", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert missing_tel.status_code == 201
    assert missing_tel.json()["status"] == "blocked"
    assert missing_tel.json()["riskSnapshot"]["fxRiskVerdict"]["enforcementMode"] == "enforce"
    assert missing_tel.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MISSING_REQUIRED_INPUT"

    # 5. Stale news telemetry blocks live orders
    _write_telemetry(telemetry_file, news_blackout=False, news_age_s=600, open_positions=[])
    stale_news = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-stale-news", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert stale_news.status_code == 201
    assert stale_news.json()["status"] == "blocked"
    assert stale_news.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_STALE_MARKET_OR_ACCOUNT_FEED"

    # 6. Active news blackout blocks live orders
    _write_telemetry(telemetry_file, news_blackout=True, open_positions=[])
    news_blk = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-news-blk", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert news_blk.status_code == 201
    assert news_blk.json()["status"] == "blocked"
    assert news_blk.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_NEWS_BLACKOUT_ACTIVE"

    # 7. Missing equity watermarks / open_positions fail closed on live
    _write_telemetry(telemetry_file, news_blackout=False, include_account=False)
    no_acct_tel = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-nowm-01", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert no_acct_tel.status_code == 201
    assert no_acct_tel.json()["status"] == "blocked"
    assert no_acct_tel.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MISSING_REQUIRED_INPUT"

    # 8. Reviewer's exact attack: 0.5-lot live buy with near-zero stop (0.0001) even with fresh telemetry
    #    and FX_RISK_ENFORCEMENT_MODE=shadow MUST BE HARD-BLOCKED!
    _write_telemetry(telemetry_file, news_blackout=False, open_positions=[])
    big_bad = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-05lot-bad", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.5, "stopLoss": 0.0001},
    )
    assert big_bad.status_code == 201
    assert big_bad.json()["status"] == "blocked"
    assert big_bad.json()["riskSnapshot"]["fxRiskVerdict"]["enforcementMode"] == "enforce"
    assert big_bad.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_TRADE_RISK_CAP_EXCEEDED"
    assert fake.submit_calls == 0

    # 9. Missing quoteAt MUST fail closed (never treated as fresh!)
    fake.send_quote_at = False
    no_quote_at = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-no-quoteat", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert no_quote_at.status_code == 201
    assert no_quote_at.json()["status"] == "blocked"
    assert no_quote_at.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MISSING_REQUIRED_INPUT"
    fake.send_quote_at = True

    # 10. Valid capped live order WITH fresh telemetry & quoteAt -> APPROVED (ALLOW, enforce) & FILLED!
    no_sl = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-no-sl-01", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01},
    )
    assert no_sl.status_code == 422

    validated = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-ok-01", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert validated.status_code == 201, validated.text
    order = validated.json()
    assert order["status"] == "validated", order["error"]
    verdict = order["riskSnapshot"]["fxRiskVerdict"]
    assert verdict["environment"] == "live"
    assert verdict["enforcementMode"] == "enforce"
    assert verdict["decision"] == "ALLOW"
    assert verdict["wouldBlock"] is False
    assert verdict["manifestId"] == live_manifest_id
    assert verdict["equityUsedUsd"] == pytest.approx(10_000.0)

    assert client.post(f"/api/v1/brokers/orders/{order['id']}/submit", json={"confirmation": "SEND DEMO ORDER"}).status_code == 422
    submitted = client.post(f"/api/v1/brokers/orders/{order['id']}/submit", json={"confirmation": "SEND LIVE ORDER"})
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "filled"
    assert submitted.json()["liveOrderSent"] is True
    assert fake.submit_calls == 1

    # 11. Tampered data file after a -20% drop ($10k -> $8k) CANNOT hide the daily loss!
    fake.equity = 8_000.0
    fake.balance = 8_000.0
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/check").status_code == 200
    _write_telemetry(telemetry_file, news_blackout=False, open_positions=[], day_start=8_000.0, hwm=8_000.0)
    spoof_wm = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-spoof-wm", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert spoof_wm.status_code == 201
    assert spoof_wm.json()["status"] == "blocked"
    assert spoof_wm.json()["riskSnapshot"]["fxRiskVerdict"]["observedDayStartEquityUsd"] == pytest.approx(10_000.0)
    assert spoof_wm.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_DAILY_LOSS_LIMIT_BREACHED"

    # Unverified negative cash flow (fake withdrawal) also cannot hide the -20% loss
    _write_telemetry(telemetry_file, news_blackout=False, open_positions=[], day_start=10_000.0, hwm=10_000.0, net_cash_flows=-2_000.0)
    spoof_cf = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-spoof-cf", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert spoof_cf.status_code == 201
    assert spoof_cf.json()["status"] == "blocked"
    assert spoof_cf.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_DAILY_LOSS_LIMIT_BREACHED"

    # Mismatched telemetry equity_usd is rejected immediately
    _write_telemetry(telemetry_file, news_blackout=False, open_positions=[], day_start=10_000.0, hwm=10_000.0, equity_usd=10_000.0)
    spoof_eq = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-spoof-eq", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert spoof_eq.status_code == 201
    assert spoof_eq.json()["status"] == "blocked"
    assert spoof_eq.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_ACCOUNT_MISMATCH"
    fake.equity = 10_000.0
    fake.balance = 9_500.0

    # 11b. Hidden-positions exploit: telemetry claims [] while broker has 3 open legs -> BLOCKED!
    _write_telemetry(telemetry_file, news_blackout=False, open_positions=[])
    pos_sample = {"symbol": "EURUSD.r", "side": "buy", "volume_lots": 0.01, "notional_usd": 1080.0, "stop_risk_usd": 2.0, "p90_daily_vol": 0.008, "magic": 731306}
    fake.open_positions = [pos_sample, pos_sample, pos_sample]
    hidden_pos = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-hidden-pos", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert hidden_pos.status_code == 201
    assert hidden_pos.json()["status"] == "blocked"
    assert hidden_pos.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_ACCOUNT_MISMATCH"

    # Even when telemetry matches or omits open_positions, 2 open + 1 pending = 3 -> 4th blocked!
    _write_telemetry(telemetry_file, news_blackout=False, open_positions=None)
    fake.open_positions = [pos_sample, pos_sample]
    fake.pending_orders = [{**pos_sample, "kind": "pending"}]
    fourth_leg = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-4th-pending", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert fourth_leg.status_code == 201
    assert fourth_leg.json()["status"] == "blocked"
    assert fourth_leg.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MAX_OPEN_POSITIONS_EXCEEDED"

    # Unknown pending orders lookup fails closed
    fake.pending_orders = None
    fake.pending_unknown = True
    pend_unk = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-pend-unk", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert pend_unk.status_code == 201
    assert pend_unk.json()["status"] == "blocked"
    assert pend_unk.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MISSING_REQUIRED_INPUT"
    fake.pending_unknown = False
    fake.pending_orders = []

    # cTrader-style missing openPositions (even when telemetry says open_positions: []) MUST fail closed on live!
    _write_telemetry(telemetry_file, news_blackout=False, open_positions=[])
    fake.open_positions = None
    ct_no_pos = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-ct-nopos", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert ct_no_pos.status_code == 201
    assert ct_no_pos.json()["status"] == "blocked"
    assert ct_no_pos.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MISSING_REQUIRED_INPUT"

    # MT5 openPositionsUnknown=True (even when telemetry says open_positions: []) MUST fail closed on live!
    fake.positions_unknown = True
    mt5_pos_unk = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-mt5-posunk", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert mt5_pos_unk.status_code == 201
    assert mt5_pos_unk.json()["status"] == "blocked"
    assert mt5_pos_unk.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MISSING_REQUIRED_INPUT"
    fake.positions_unknown = False
    fake.open_positions = []

    # Defense-in-depth: missing UTC offset basis or negative serverUtcOffsetSeconds is rejected in fx_risk as well
    fake.utc_offset = -10800
    neg_off = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-neg-offset", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert neg_off.status_code == 201
    assert neg_off.json()["status"] == "blocked"
    assert neg_off.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_STALE_MARKET_OR_ACCOUNT_FEED"
    fake.utc_offset = 0

    # Operator-seeded FX_RISK_BASELINE_FILE catches losses prior to first connection
    baseline_file = tmp_path / "baseline.json"
    baseline_file.write_text(json.dumps({"9839": {"day_start_equity_usd": 12_000.0, "high_water_mark_usd": 12_500.0}}), encoding="utf-8")
    base_settings = replace(live_settings, fx_risk_baseline_file=str(baseline_file))
    monkeypatch.setattr(fx_risk_service, "settings", base_settings)
    early_loss = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-early-baseline", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert early_loss.status_code == 201
    assert early_loss.json()["status"] == "blocked"
    assert early_loss.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_DAILY_LOSS_LIMIT_BREACHED"

    # Bad/missing/malformed FX_RISK_BASELINE_FILE must fail closed instead of being silently ignored
    baseline_file.write_text("{not valid json", encoding="utf-8")
    bad_json = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-bad-base-json", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert bad_json.status_code == 201
    assert bad_json.json()["status"] == "blocked"
    assert bad_json.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MISSING_REQUIRED_INPUT"

    baseline_file.write_text(json.dumps({"9839": {"day_start_equity_usd": -500.0}}), encoding="utf-8")
    bad_num = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-bad-base-num", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert bad_num.status_code == 201
    assert bad_num.json()["status"] == "blocked"
    assert bad_num.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MISSING_REQUIRED_INPUT"

    missing_base = replace(live_settings, fx_risk_baseline_file=str(tmp_path / "does-not-exist.json"))
    monkeypatch.setattr(fx_risk_service, "settings", missing_base)
    miss_res = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-miss-base", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert miss_res.status_code == 201
    assert miss_res.json()["status"] == "blocked"
    assert miss_res.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MISSING_REQUIRED_INPUT"
    monkeypatch.setattr(fx_risk_service, "settings", live_settings)

    # historyDealsUnknown=True must fail closed on live orders
    fake.history_unknown = True
    hist_unk = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-hist-unk", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert hist_unk.status_code == 201
    assert hist_unk.json()["status"] == "blocked"
    assert hist_unk.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_MISSING_REQUIRED_INPUT"
    fake.history_unknown = False

    # Same-day deposit before an audit observation must NOT be double-counted as a false daily loss
    from app.audit import append_audit
    from app.db import SessionLocal

    dep_time = datetime.now(timezone.utc) - timedelta(minutes=5)
    with SessionLocal() as db:
        append_audit(
            db, "broker.connection_succeeded", "owner", "acct-dep-only",
            {"account_id": "acct-dep-only", "currency": "USD", "equity": 10_500.0, "balance": 10_500.0},
            workspace="dep-ws",
        )
        db.commit()
        obs_ds, obs_hwm = fx_risk_service._observed_equity_watermarks(
            db, "dep-ws", {"acct-dep-only"},
            account_currency="USD", usd_per_ccy=1.0, now=datetime.now(timezone.utc),
            broker_balance_deals=[(dep_time, 500.0)],
        )
        assert obs_ds == pytest.approx(10_000.0)
        assert obs_hwm == pytest.approx(10_500.0)
        # Without broker_balance_deals, the unadjusted post-deposit snapshot is 10_500 (proves fix matters!)
        unadj_ds, _ = fx_risk_service._observed_equity_watermarks(
            db, "dep-ws", {"acct-dep-only"},
            account_currency="USD", usd_per_ccy=1.0, now=datetime.now(timezone.utc),
        )
        assert unadj_ds == pytest.approx(10_500.0)

    # Also verify end-to-end API path passes cleanly with a broker-verified deposit and zero false daily loss
    fake.equity = 10_500.0
    fake.balance = 10_500.0
    fake.history_day_start = 10_000.0
    fake.history_net_flows = 500.0
    fake.history_balance_deals = [{"at": dep_time.isoformat(), "amount": 500.0}]
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/check").status_code == 200
    _write_telemetry(telemetry_file, news_blackout=False, open_positions=[], day_start=10_000.0, hwm=10_500.0, net_cash_flows=500.0, equity_usd=10_500.0)
    dep_ok = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-dep-no-dbl", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert dep_ok.status_code == 201
    assert dep_ok.json()["status"] == "validated", dep_ok.json()
    verdict_dep = dep_ok.json()["riskSnapshot"]["fxRiskVerdict"]
    assert verdict_dep["dayStartEquityUsedUsd"] == pytest.approx(10_000.0)

    # Even if telemetry omits the deposit (net_cash_flows=0), broker-verified history still counts it
    # and does NOT falsely double-count it against day_start_eq (so a -$300 loss + $500 deposit = -$300, blocked!)
    fake.equity = 10_200.0
    fake.balance = 10_200.0
    fake.history_day_start = 10_000.0
    fake.history_net_flows = 500.0
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/check").status_code == 200
    _write_telemetry(telemetry_file, news_blackout=False, open_positions=[], day_start=10_000.0, hwm=10_500.0, net_cash_flows=0.0, equity_usd=10_200.0)
    dep_loss = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-dep-plus-loss", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert dep_loss.status_code == 201
    assert dep_loss.json()["status"] == "blocked", dep_loss.json()
    assert dep_loss.json()["riskSnapshot"]["fxRiskVerdict"]["subCode"] == "ERR_DAILY_LOSS_LIMIT_BREACHED"

    # Restore fake defaults for remaining assertions
    fake.equity = 10_000.0
    fake.balance = 9_500.0
    fake.history_day_start = None
    fake.history_net_flows = None
    fake.history_balance_deals = None
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/check").status_code == 200
    _write_telemetry(telemetry_file, news_blackout=False, open_positions=[])

    # 12. Raising kill switch flips /health, /auth/session, /system/config, and halts live validation immediately!
    kill_file.write_text("halt", encoding="utf-8")
    health_halted = client.get("/api/v1/health").json()
    assert health_halted["liveTrading"] is False
    assert health_halted["liveRoutingLocked"] is True
    assert client.get("/api/v1/auth/session").json()["liveTrading"] is False
    assert client.get("/api/v1/system/config").json()["capabilities"]["liveTrading"] is False
    assert client.get("/api/v1/brokers/capabilities").json()["liveRoutingLocked"] is True
    halted = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-halt-01", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert halted.status_code == 423
    kill_file.unlink()

    # 13. Newer live policy strictly revokes older live policies (even across tiers!)
    dropped = client.post(
        "/api/v1/risk/fx/manifests",
        json={"tier": "live_cent", "environment": "live", "brokerAllowlist": ["justmarkets"], "connectionIds": ["2222"]},
    )
    assert dropped.status_code == 201
    assert dropped.json()["policySeq"] > live_manifest.json()["policySeq"]
    revoked = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-revoked-01", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.0770},
    )
    assert revoked.status_code == 423
    assert "revoked" in revoked.json()["detail"].lower()

    with SessionLocal() as db:
        risk_events = db.query(AuditEvent).filter(AuditEvent.event_type == "broker.order_risk_evaluated").all()
        assert len(risk_events) >= 11
        assert verify_audit_chain(db) is True
