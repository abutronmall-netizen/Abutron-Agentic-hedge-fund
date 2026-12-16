from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from abutron_risk_core import (
    ERROR_CODE,
    AccountLimits,
    AccountRiskState,
    BucketLimit,
    OpenPositionRisk,
    OrderIntent,
    RiskPolicyManifest,
    RiskPolicyScope,
    SafetyLimitSubCode,
    UnknownInstrumentError,
    decompose_symbol,
    evaluate_order_intent,
    generate_ed25519_keypair,
    sign_manifest,
    tier_account_limits,
    tier_volatility_config,
)
from app.audit import verify_audit_chain
from app.config import settings
from app.db import SessionLocal
from app.models import RiskPolicyManifestRecord
from app.services import fx_risk as fx_risk_service
from app.services.fx_risk import reset_ephemeral_keypair_for_tests

NOW = datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc)


def _make_manifest(
    private_pem: bytes,
    *,
    tier: str = "demo",
    environment: str = "demo",
    policy_seq: int = 1,
    expires_delta: timedelta = timedelta(hours=24),
    account_limits: AccountLimits | None = None,
    exposure_buckets: dict[str, BucketLimit] | None = None,
    connection_ids: list[str] | None = None,
    broker_allowlist: list[str] | None = None,
):
    manifest = RiskPolicyManifest(
        policy_version=f"test-{tier}-v{policy_seq}",
        policy_seq=policy_seq,
        issued_at=NOW - timedelta(minutes=5),
        expires_at=NOW + expires_delta,
        scope=RiskPolicyScope(
            workspace="alpha-lab",
            tier=tier,  # type: ignore[arg-type]
            environment=environment,  # type: ignore[arg-type]
            broker_allowlist=broker_allowlist or ["ic_markets", "fp_markets"],
            connection_ids=connection_ids or [],
        ),
        account_limits=account_limits or tier_account_limits(tier),  # type: ignore[arg-type]
        volatility_scaling=tier_volatility_config(tier),  # type: ignore[arg-type]
        **({"exposure_buckets": exposure_buckets} if exposure_buckets else {}),
    )
    return sign_manifest(manifest, private_pem)


def _make_state(**overrides) -> AccountRiskState:
    base = {
        "connection_id": "cid_demo_001",
        "broker": "ic_markets",
        "environment": "demo",
        "account_currency": "USD",
        "equity_usd": 100_000.0,
        "day_start_equity_usd": 100_000.0,
        "high_water_mark_usd": 100_000.0,
        "net_cash_flows_today_usd": 0.0,
        "snapshot_at": NOW - timedelta(seconds=5),
        "open_positions": [],
        "daily_orders_count": 0,
        "kill_switch_active": False,
        "market_open": True,
        "news_blackout_active": False,
    }
    base.update(overrides)
    return AccountRiskState(**base)


def _make_intent(**overrides) -> OrderIntent:
    base = {
        "client_order_id": "ord_000001",
        "connection_id": "cid_demo_001",
        "broker": "ic_markets",
        "environment": "demo",
        "symbol": "EURUSD.r",
        "side": "buy",
        "volume_lots": 0.5,
        "volume_min_lots": 0.01,
        "notional_usd": 50_000.0,
        "stop_loss_risk_usd": 150.0,  # +10% buffer = $165 = 0.165% <= 0.20%
        "stop_distance": 0.0030,
        "spread": 0.0001,
        "p90_daily_vol": 0.008,  # 50k * 0.008 / 100k = 0.40%
        "quote_at": NOW - timedelta(seconds=5),
        "vol_at": NOW - timedelta(seconds=10),
    }
    base.update(overrides)
    return OrderIntent(**base)


def test_decompose_symbol_handles_fx_metals_indices_crypto_and_suffixes():
    assert decompose_symbol("EURUSD.r", "buy") == [("EUR", 1.0), ("USD", -1.0)]
    assert decompose_symbol("EURUSD.raw", "sell") == [("EUR", -1.0), ("USD", 1.0)]
    assert decompose_symbol("XAUUSD.c", "buy") == [("XAU_METALS", 1.0), ("USD", -1.0)]
    assert decompose_symbol("BTCUSD", "sell") == [("CRYPTO", -1.0), ("USD", 1.0)]
    assert decompose_symbol("XTIUSD", "buy") == [("ENERGY", 1.0), ("USD", -1.0)]
    assert decompose_symbol("DE40", "buy") == [("EQUITY_INDICES", 1.0)]
    assert decompose_symbol("Volatility 75 Index.0", "buy") == [("SYNTH_VOL", 1.0)]
    with pytest.raises(UnknownInstrumentError):
        decompose_symbol("MYSTERYCOIN", "buy")


def test_minlot_floor_override_is_impossible_in_schema():
    with pytest.raises(ValidationError):
        AccountLimits(
            max_risk_per_trade_pct=0.2,
            max_aggregate_open_risk_pct=2.0,
            max_daily_loss_pct=3.0,
            max_drawdown_pct=10.0,
            max_open_positions=3,
            max_daily_orders=10,
            allow_minlot_floor_override=True,  # type: ignore[arg-type]
        )


def test_happy_path_allow_and_metrics():
    priv, pub, key_id = generate_ed25519_keypair()
    signed = _make_manifest(priv)
    verdict = evaluate_order_intent(signed, _make_intent(), _make_state(), {key_id: pub}, now=NOW)
    assert verdict.allowed is True
    assert verdict.decision == "ALLOW"
    assert verdict.error_code is None
    assert verdict.sub_code is None
    assert verdict.metrics["order_stop_risk_pct"] == pytest.approx(0.165)
    assert verdict.metrics["order_vol_adjusted_pct"] == pytest.approx(0.4)
    assert verdict.metrics["buckets"]["EUR"] == {"gross_pct": 0.4, "net_pct": 0.4}
    assert verdict.metrics["buckets"]["USD"] == {"gross_pct": 0.4, "net_pct": -0.4}
    assert len(verdict.checks) == 10


def test_tampered_manifest_and_untrusted_key_and_expiry_and_rollback():
    priv, pub, key_id = generate_ed25519_keypair()
    _, other_pub, other_id = generate_ed25519_keypair()
    signed = _make_manifest(priv, policy_seq=5)

    # Mutate cap without re-signing -> signature failure
    tampered_manifest = signed.manifest.model_copy(
        update={"account_limits": signed.manifest.account_limits.model_copy(update={"max_risk_per_trade_pct": 2.0})}
    )
    tampered = signed.model_copy(update={"manifest": tampered_manifest})
    verdict = evaluate_order_intent(tampered, _make_intent(), _make_state(), {key_id: pub}, now=NOW)
    assert verdict.sub_code == SafetyLimitSubCode.ERR_POLICY_SIGNATURE_INVALID
    assert verdict.error_code == ERROR_CODE

    # Wrong trusted key -> untrusted key_id
    verdict = evaluate_order_intent(signed, _make_intent(), _make_state(), {other_id: other_pub}, now=NOW)
    assert verdict.sub_code == SafetyLimitSubCode.ERR_POLICY_SIGNATURE_INVALID

    # Expired manifest
    expired = _make_manifest(priv, expires_delta=timedelta(seconds=1))
    verdict = evaluate_order_intent(expired, _make_intent(), _make_state(), {key_id: pub}, now=NOW + timedelta(minutes=2))
    assert verdict.sub_code == SafetyLimitSubCode.ERR_POLICY_EXPIRED

    # Rollback attempt (older policy_seq)
    verdict = evaluate_order_intent(signed, _make_intent(), _make_state(), {key_id: pub}, now=NOW, min_policy_seq=6)
    assert verdict.sub_code == SafetyLimitSubCode.ERR_POLICY_ROLLBACK


def test_kill_switch_live_lock_scope_and_account_mismatch():
    priv, pub, key_id = generate_ed25519_keypair()
    signed = _make_manifest(priv, connection_ids=["cid_demo_001"])

    v_kill = evaluate_order_intent(signed, _make_intent(), _make_state(kill_switch_active=True), {key_id: pub}, now=NOW)
    assert v_kill.sub_code == SafetyLimitSubCode.ERR_KILL_SWITCH_ACTIVE

    live_signed = _make_manifest(priv, tier="live_standard", environment="live")
    v_live = evaluate_order_intent(
        live_signed,
        _make_intent(environment="live"),
        _make_state(environment="live"),
        {key_id: pub},
        now=NOW,
        allow_live=False,
    )
    assert v_live.sub_code == SafetyLimitSubCode.ERR_LIVE_ROUTING_LOCKED

    v_mismatch = evaluate_order_intent(signed, _make_intent(connection_id="cid_other"), _make_state(), {key_id: pub}, now=NOW)
    assert v_mismatch.sub_code == SafetyLimitSubCode.ERR_ACCOUNT_MISMATCH

    v_scope = evaluate_order_intent(
        signed,
        _make_intent(connection_id="cid_unlisted"),
        _make_state(connection_id="cid_unlisted"),
        {key_id: pub},
        now=NOW,
    )
    assert v_scope.sub_code == SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH


def test_market_closed_distinguished_from_stale_feed_and_fx_rate_freshness():
    priv, pub, key_id = generate_ed25519_keypair()
    signed = _make_manifest(priv)

    v_closed = evaluate_order_intent(
        signed,
        _make_intent(quote_at=NOW - timedelta(hours=20)),
        _make_state(market_open=False, snapshot_at=NOW - timedelta(hours=20)),
        {key_id: pub},
        now=NOW,
    )
    assert v_closed.sub_code == SafetyLimitSubCode.ERR_MARKET_CLOSED

    v_stale = evaluate_order_intent(signed, _make_intent(quote_at=NOW - timedelta(seconds=120)), _make_state(), {key_id: pub}, now=NOW)
    assert v_stale.sub_code == SafetyLimitSubCode.ERR_STALE_MARKET_OR_ACCOUNT_FEED

    # Non-USD account (e.g., JM USC cent or UM EUR) requires fresh FX conversion timestamp
    v_fx_missing = evaluate_order_intent(signed, _make_intent(), _make_state(account_currency="EUR", account_currency_fx_at=None), {key_id: pub}, now=NOW)
    assert v_fx_missing.sub_code == SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT

    v_fx_stale = evaluate_order_intent(
        signed,
        _make_intent(),
        _make_state(account_currency="USC", account_currency_fx_at=NOW - timedelta(seconds=90)),
        {key_id: pub},
        now=NOW,
    )
    assert v_fx_stale.sub_code == SafetyLimitSubCode.ERR_STALE_MARKET_OR_ACCOUNT_FEED


def test_news_tristate_and_spread_to_stop_and_minlot_denial():
    priv, pub, key_id = generate_ed25519_keypair()
    signed = _make_manifest(priv)

    assert evaluate_order_intent(signed, _make_intent(), _make_state(news_blackout_active=None), {key_id: pub}, now=NOW).sub_code == SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT
    assert evaluate_order_intent(signed, _make_intent(), _make_state(news_blackout_active=True, news_reason="CPI"), {key_id: pub}, now=NOW).sub_code == SafetyLimitSubCode.ERR_NEWS_BLACKOUT_ACTIVE
    assert evaluate_order_intent(signed, _make_intent(spread=0.0010, stop_distance=0.0030), _make_state(), {key_id: pub}, now=NOW).sub_code == SafetyLimitSubCode.ERR_SPREAD_TOO_WIDE

    # Min lot exceeding 0.20% cap must DENY with ERR_MIN_LOT_EXCEEDS_RISK_CAP (no floor override!)
    v_minlot = evaluate_order_intent(
        signed,
        _make_intent(volume_lots=0.01, volume_min_lots=0.01, stop_loss_risk_usd=250.0),
        _make_state(),
        {key_id: pub},
        now=NOW,
    )
    assert v_minlot.sub_code == SafetyLimitSubCode.ERR_MIN_LOT_EXCEEDS_RISK_CAP

    # Non-min-lot exceeding cap returns ERR_TRADE_RISK_CAP_EXCEEDED
    v_cap = evaluate_order_intent(
        signed,
        _make_intent(volume_lots=1.0, volume_min_lots=0.01, stop_loss_risk_usd=250.0),
        _make_state(),
        {key_id: pub},
        now=NOW,
    )
    assert v_cap.sub_code == SafetyLimitSubCode.ERR_TRADE_RISK_CAP_EXCEEDED


def test_aggregate_open_risk_all_magics_unverified_stop_and_counts():
    priv, pub, key_id = generate_ed25519_keypair()
    signed = _make_manifest(priv)

    # Unverified stop on another magic (e.g. copier trade) fails closed!
    copier_unverified = OpenPositionRisk(symbol="XAUUSD", side="buy", volume_lots=0.1, notional_usd=25_000, stop_risk_usd=None, p90_daily_vol=0.015, magic=731304)
    assert evaluate_order_intent(signed, _make_intent(), _make_state(open_positions=[copier_unverified]), {key_id: pub}, now=NOW).sub_code == SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT

    # Existing verified risk $1900 + buffered $165 = $2065 (2.065% > 2.00%)
    heavy = OpenPositionRisk(symbol="GBPUSD", side="buy", volume_lots=1.0, notional_usd=50_000, stop_risk_usd=1900.0, p90_daily_vol=0.008, magic=731304)
    assert evaluate_order_intent(signed, _make_intent(), _make_state(open_positions=[heavy]), {key_id: pub}, now=NOW).sub_code == SafetyLimitSubCode.ERR_AGGREGATE_OPEN_RISK_EXCEEDED

    # Max open positions (3)
    three = [
        OpenPositionRisk(symbol="AUDUSD", side="buy", volume_lots=0.1, notional_usd=10_000, stop_risk_usd=50.0, p90_daily_vol=0.008),
        OpenPositionRisk(symbol="NZDUSD", side="buy", volume_lots=0.1, notional_usd=10_000, stop_risk_usd=50.0, p90_daily_vol=0.008),
        OpenPositionRisk(symbol="USDCAD", side="buy", volume_lots=0.1, notional_usd=10_000, stop_risk_usd=50.0, p90_daily_vol=0.008),
    ]
    assert evaluate_order_intent(signed, _make_intent(), _make_state(open_positions=three), {key_id: pub}, now=NOW).sub_code == SafetyLimitSubCode.ERR_MAX_OPEN_POSITIONS_EXCEEDED

    # Max daily orders (18 for demo)
    assert evaluate_order_intent(signed, _make_intent(), _make_state(daily_orders_count=18), {key_id: pub}, now=NOW).sub_code == SafetyLimitSubCode.ERR_MAX_DAILY_ORDERS_EXCEEDED


def test_vol_adjusted_size_and_gross_vs_net_bucket_caps_and_unknown_symbol():
    priv, pub, key_id = generate_ed25519_keypair()
    signed = _make_manifest(priv)

    # Order vol-adjusted = 250k * 0.012 / 100k = 3.0% > 2.5% demo cap
    v_vol = evaluate_order_intent(signed, _make_intent(notional_usd=250_000.0, p90_daily_vol=0.012), _make_state(), {key_id: pub}, now=NOW)
    assert v_vol.sub_code == SafetyLimitSubCode.ERR_VOL_ADJUSTED_SIZE_EXCEEDED

    # Gross USD cap test: LONG EURUSD (-USD) + SHORT GBPUSD (+USD) cancel net USD to ~0%,
    # yet GROSS USD = 2.0% + 2.2% = 4.2% > 4.0% gross cap -> MUST DENY!
    pos_short_gbp = OpenPositionRisk(
        symbol="GBPUSD",
        side="sell",
        volume_lots=2.0,
        notional_usd=220_000.0,
        stop_risk_usd=100.0,
        p90_daily_vol=0.01,  # +2.2% USD leg
    )
    v_gross = evaluate_order_intent(
        signed,
        _make_intent(symbol="EURUSD", side="buy", notional_usd=200_000.0, p90_daily_vol=0.01),  # -2.0% USD leg
        _make_state(open_positions=[pos_short_gbp]),
        {key_id: pub},
        now=NOW,
    )
    assert v_gross.sub_code == SafetyLimitSubCode.ERR_CURRENCY_BUCKET_CAP_EXCEEDED
    assert v_gross.metrics["buckets"]["USD"]["net_pct"] == pytest.approx(0.2)
    assert v_gross.metrics["buckets"]["USD"]["gross_pct"] == pytest.approx(4.2)

    # Unknown instrument fails closed
    assert evaluate_order_intent(signed, _make_intent(symbol="FAKEPAIR"), _make_state(), {key_id: pub}, now=NOW).sub_code == SafetyLimitSubCode.ERR_UNKNOWN_INSTRUMENT


def test_cash_flow_adjusted_daily_loss_and_drawdown():
    priv, pub, key_id = generate_ed25519_keypair()
    signed = _make_manifest(priv)

    # Withdrawal of $5,000 must NOT trip daily loss when HWM is also withdrawal-adjusted
    v_withdraw = evaluate_order_intent(
        signed,
        _make_intent(),
        _make_state(
            equity_usd=95_000.0,
            day_start_equity_usd=100_000.0,
            high_water_mark_usd=95_000.0,
            net_cash_flows_today_usd=-5_000.0,
        ),
        {key_id: pub},
        now=NOW,
    )
    assert v_withdraw.allowed is True
    assert v_withdraw.metrics["daily_loss_pct"] == pytest.approx(0.0)

    # True 2.5% daily loss breaches 2.0% limit
    v_dl = evaluate_order_intent(
        signed,
        _make_intent(),
        _make_state(equity_usd=97_500.0, day_start_equity_usd=100_000.0, high_water_mark_usd=100_000.0),
        {key_id: pub},
        now=NOW,
    )
    assert v_dl.sub_code == SafetyLimitSubCode.ERR_DAILY_LOSS_LIMIT_BREACHED

    # True 12.5% drawdown breaches 12.0% demo limit
    v_dd = evaluate_order_intent(
        signed,
        _make_intent(),
        _make_state(equity_usd=87_500.0, day_start_equity_usd=88_000.0, high_water_mark_usd=100_000.0),
        {key_id: pub},
        now=NOW,
    )
    assert v_dd.sub_code == SafetyLimitSubCode.ERR_MAX_DRAWDOWN_BREACHED


def test_api_manifest_issuance_evaluation_rollback_emergency_stop_and_audit(client, monkeypatch):
    reset_ephemeral_keypair_for_tests()
    monkeypatch.setattr(fx_risk_service, "settings", replace(settings, fx_risk_signing_private_key_pem="", environment="development"))

    # Workspace RiskPolicy defaults: max_daily_loss=2%, max_drawdown=12%.
    # Attempting to issue a manifest exceeding the 2% ceiling -> 422!
    too_loose_limits = tier_account_limits("demo").model_copy(update={"max_daily_loss_pct": 3.0})
    too_loose = client.post("/api/v1/risk/fx/manifests", json={"tier": "demo", "accountLimits": too_loose_limits.model_dump()})
    assert too_loose.status_code == 422

    # Default demo preset complies with RiskPolicy ceilings out of the box.
    created1 = client.post("/api/v1/risk/fx/manifests", json={"tier": "demo"})
    assert created1.status_code == 201
    m1 = created1.json()
    assert m1["policySeq"] == 1
    assert m1["environment"] == "demo"
    assert m1["liveRoutingLocked"] is True
    assert m1["ephemeralSigningKey"] is True

    # Live manifest issuance is locked by default (423 until FX_LIVE_MANIFEST_SIGNING_ENABLED=true)
    live_try = client.post("/api/v1/risk/fx/manifests", json={"tier": "live_standard", "environment": "live"})
    assert live_try.status_code == 423

    # Issue v2 -> seq increments
    created2 = client.post("/api/v1/risk/fx/manifests", json={"tier": "demo"})
    assert created2.status_code == 201
    assert created2.json()["policySeq"] == 2

    # Public key endpoint works
    pk = client.get("/api/v1/risk/fx/public-key")
    assert pk.status_code == 200
    assert pk.json()["algorithm"] == "ed25519"
    assert pk.json()["keyId"] == m1["keyId"]

    now_iso = datetime.now(timezone.utc).isoformat()
    intent_payload = {
        "client_order_id": "fx_api_001",
        "connection_id": "cid_demo_api",
        "broker": "ic_markets",
        "environment": "demo",
        "symbol": "EURUSD",
        "side": "buy",
        "volume_lots": 0.25,
        "volume_min_lots": 0.01,
        "notional_usd": 25000.0,
        "stop_loss_risk_usd": 120.0,
        "stop_distance": 0.0030,
        "spread": 0.0001,
        "p90_daily_vol": 0.008,
        "quote_at": now_iso,
        "vol_at": now_iso,
    }
    state_payload = {
        "connection_id": "cid_demo_api",
        "broker": "ic_markets",
        "environment": "demo",
        "account_currency": "USD",
        "equity_usd": 100000.0,
        "day_start_equity_usd": 100000.0,
        "high_water_mark_usd": 100000.0,
        "snapshot_at": now_iso,
        "open_positions": [],
        "daily_orders_count": 0,
        "market_open": True,
        "news_blackout_active": False,
    }

    # Latest manifest allows order
    ok_res = client.post("/api/v1/risk/fx/evaluate", json={"tier": "demo", "intent": intent_payload, "state": state_payload})
    assert ok_res.status_code == 200
    assert ok_res.json()["verdict"]["decision"] == "ALLOW"
    assert ok_res.json()["externalOrderSent"] is False

    # Evaluating superseded manifest m1 triggers ERR_POLICY_ROLLBACK
    old_res = client.post(
        "/api/v1/risk/fx/evaluate",
        json={"tier": "demo", "manifestId": m1["id"], "intent": intent_payload, "state": state_payload},
    )
    assert old_res.status_code == 200
    assert old_res.json()["verdict"]["sub_code"] == "ERR_POLICY_ROLLBACK"

    # Workspace emergency stop immediately blocks FX evaluation with ERR_KILL_SWITCH_ACTIVE
    assert client.post("/api/v1/risk/emergency-stop").status_code == 200
    halted_res = client.post("/api/v1/risk/fx/evaluate", json={"tier": "demo", "intent": intent_payload, "state": state_payload})
    assert halted_res.status_code == 200
    assert halted_res.json()["verdict"]["sub_code"] == "ERR_KILL_SWITCH_ACTIVE"

    # Immutable manifest ORM guard blocks mutations
    with SessionLocal() as db:
        assert verify_audit_chain(db)
        rec = db.query(RiskPolicyManifestRecord).filter_by(id=m1["id"]).one()
        rec.policy_version = "tampered"
        with pytest.raises(PermissionError):
            db.flush()
        db.rollback()

    # Production without configured Ed25519 private key fails closed (503)
    monkeypatch.setattr(fx_risk_service, "settings", replace(settings, fx_risk_signing_private_key_pem="", environment="production"))
    assert client.get("/api/v1/risk/fx/public-key").status_code == 503

    # Production with configured Ed25519 private key signs non-ephemerally
    import base64

    priv, _, expected_key_id = generate_ed25519_keypair()
    monkeypatch.setattr(
        fx_risk_service,
        "settings",
        replace(settings, fx_risk_signing_private_key_pem=base64.b64encode(priv).decode("ascii"), environment="production"),
    )
    prod_pk = client.get("/api/v1/risk/fx/public-key")
    assert prod_pk.status_code == 200
    assert prod_pk.json()["ephemeral"] is False
    assert prod_pk.json()["keyId"] == expected_key_id

    # Workspace isolation: beta-lab cannot see alpha-lab manifests
    other_ws = client.get("/api/v1/risk/fx/manifests", headers={"X-Workspace": "beta-lab"})
    assert other_ws.status_code == 200
    assert other_ws.json() == []
