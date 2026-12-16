from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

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


def test_live_standard_and_live_cent_allow_only_with_all_four_gates(tmp_path: Path):
    priv, pub, key_id = generate_ed25519_keypair()
    cid = "aabbccdd11223344556677889900aabb"
    allow_file = tmp_path / "justmarkets-live-trading.allow"
    allow_file.write_text(f"# approved live accounts\n{cid}\n", encoding="utf-8")

    # live_standard: $10,000 * 0.15% = $15 buffered budget; $300 SL/lot * 1.10 = $330/lot -> floored 0.04 lots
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
    assert res_std["decision"] == "ALLOW"
    assert res_std["environment"] == "live"
    assert res_std["live_routing_locked"] is False
    assert res_std["recommended_volume_lots"] == pytest.approx(0.04)

    # live_cent (USC): 1,000,000 USC = $10,000 * 0.20% = $20 buffered / $330 = 0.0606 -> floored 0.06 lots
    snap_cent = _write_live_snapshot(tmp_path, cid=cid, currency="USC", equity=1_000_000.0)
    signed_cent = _signed_live_manifest(priv, tier="live_cent")
    res_cent = evaluate_snapshot_gate(
        signed_manifest=signed_cent,
        trusted_public_keys={key_id: pub},
        account_file=snap_cent,
        candidate=_live_candidate(),
        allow_live=True,
        live_allow_file=allow_file,
        now=NOW,
    )
    assert res_cent["allowed"] is True
    assert res_cent["recommended_volume_lots"] == pytest.approx(0.06)

    # Gate 1 missing: no --allow-live
    r1 = evaluate_snapshot_gate(
        signed_manifest=signed_std, trusted_public_keys={key_id: pub}, account_file=snap_std,
        candidate=_live_candidate(), allow_live=False, live_allow_file=allow_file, now=NOW,
    )
    assert r1["allowed"] is False and r1["sub_code"] == SafetyLimitSubCode.ERR_LIVE_ROUTING_LOCKED.value

    # Gate 2 broken: wildcard empty connection_ids
    r2 = evaluate_snapshot_gate(
        signed_manifest=_signed_live_manifest(priv, cids=[]), trusted_public_keys={key_id: pub},
        account_file=snap_std, candidate=_live_candidate(), allow_live=True, live_allow_file=allow_file, now=NOW,
    )
    assert r2["allowed"] is False and r2["sub_code"] == SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH.value

    # Gate 3 broken: allow file lacks CID (or empty like removed Ultima)
    empty_allow = tmp_path / "ultima-live-trading.allow"
    empty_allow.write_text("# removed\n", encoding="utf-8")
    r3 = evaluate_snapshot_gate(
        signed_manifest=signed_std, trusted_public_keys={key_id: pub}, account_file=snap_std,
        candidate=_live_candidate(), allow_live=True, live_allow_file=empty_allow, now=NOW,
    )
    assert r3["allowed"] is False and r3["sub_code"] == SafetyLimitSubCode.ERR_LIVE_ROUTING_LOCKED.value

    # Gate 4 broken: ROS_KILL file beside snapshot
    kill = snap_std.parent / "ROS_KILL"
    kill.write_text("stop\n", encoding="utf-8")
    r4 = evaluate_snapshot_gate(
        signed_manifest=signed_std, trusted_public_keys={key_id: pub}, account_file=snap_std,
        candidate=_live_candidate(), allow_live=True, live_allow_file=allow_file, now=NOW,
    )
    assert r4["allowed"] is False and r4["sub_code"] == SafetyLimitSubCode.ERR_KILL_SWITCH_ACTIVE.value


def test_offline_manifest_signer_cli_enforces_live_constraints_and_roundtrips(tmp_path: Path):
    priv_path = tmp_path / "keys" / "priv.pem"
    pub_path = tmp_path / "keys" / "pub.pem"
    manifest_path = tmp_path / "live_manifest.json"
    cid = "aabbccdd11223344556677889900aabb"

    assert sign_main(["keygen", "--private-out", str(priv_path), "--public-out", str(pub_path)]) == 0
    assert (priv_path.stat().st_mode & 0o777) == 0o600

    # Refuses wildcard live manifest without --connection-id
    with pytest.raises(SystemExit):
        sign_main([
            "sign", "--private-key", str(priv_path), "--workspace", "prod", "--tier", "live_standard",
            "--environment", "live", "--broker", "justmarkets", "--policy-seq", "1", "--out", str(manifest_path),
        ])

    # Refuses loosening live_standard above 0.15%
    with pytest.raises(SystemExit):
        sign_main([
            "sign", "--private-key", str(priv_path), "--workspace", "prod", "--tier", "live_standard",
            "--environment", "live", "--broker", "justmarkets", "--connection-id", cid,
            "--policy-seq", "1", "--max-risk-per-trade-pct", "1.0", "--out", str(manifest_path),
        ])

    # Valid live_standard manifest signs and passes fx_risk_gate CLI with exit 0
    assert sign_main([
        "sign", "--private-key", str(priv_path), "--workspace", "prod", "--tier", "live_standard",
        "--environment", "live", "--broker", "justmarkets", "--connection-id", cid,
        "--policy-seq", "1", "--out", str(manifest_path),
    ]) == 0
    signed = SignedRiskPolicyManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    allow_file = tmp_path / "jm.allow"
    allow_file.write_text(f"{cid}\n", encoding="utf-8")
    snap = tmp_path / "acct.txt"
    snap.write_text(
        "\n".join([
            "ABXIC_TRADE_ACCOUNT_V1", cid,
            (datetime.now(timezone.utc) - timedelta(seconds=2)).isoformat().replace("+00:00", "Z"),
            "0", "MAGIC\t731306", "CURRENCY\tUSD",
            "EQUITY\t10000", "DAY_START_EQUITY\t10000", "HIGH_WATER_MARK\t10000",
        ]),
        encoding="utf-8",
    )
    cand = _live_candidate()
    now_iso = (datetime.now(timezone.utc) - timedelta(seconds=2)).isoformat()
    cand["quote_at"] = now_iso
    cand["vol_at"] = now_iso
    cand_path = tmp_path / "cand.json"
    cand_path.write_text(json.dumps(cand), encoding="utf-8")

    assert gate_main([
        "--manifest", str(manifest_path), "--public-key", str(pub_path), "--key-id", signed.key_id,
        "--account-file", str(snap), "--candidate", str(cand_path),
        "--allow-live", "--live-allow-file", str(allow_file),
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


def test_control_plane_live_manifest_and_broker_order_require_all_five_gates(client, monkeypatch, tmp_path: Path):
    from dataclasses import replace

    from app.audit import verify_audit_chain
    from app.config import settings
    from app.db import SessionLocal
    from app.services import broker as broker_service
    from app.services import fx_risk as fx_risk_service
    from app.services.brokers.base import (
        BrokerAccountSnapshot,
        BrokerExecutionResult,
        BrokerValidation,
    )

    class LiveFakeAdapter:
        def __init__(self):
            self.submit_calls = 0

        def check_connection(self):
            return BrokerAccountSnapshot(
                account_id="330499",
                environment="live",
                broker_name="JustMarkets",
                server="JustMarkets-Live",
                currency="USD",
                balance=10_000.0,
                metadata={"mock": True},
            )

        def validate_order(self, request):
            return BrokerValidation(
                symbol=request.symbol,
                bid=1.08,
                ask=1.0801,
                reference_price=1.0801,
                estimated_notional=request.volume_lots * 1000,
                notional_currency="USD",
                metadata={"lotSize": 100_000},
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
            return BrokerExecutionResult(
                status="filled",
                broker_order_id="live-jm-1",
                broker_deal_id="deal-jm-1",
                execution_price=1.0801,
                executed_volume_lots=request.volume_lots,
            )

    fx_risk_service.reset_ephemeral_keypair_for_tests()
    fake = LiveFakeAdapter()
    allow_file = tmp_path / "live-trading.allow"
    kill_file = tmp_path / "LIVE_KILL"

    # 1. Locked by default: live manifest issuance returns 423, health reports liveTrading=False
    assert client.get("/api/v1/health").json()["liveTrading"] is False
    locked_manifest = client.post(
        "/api/v1/risk/fx/manifests",
        json={"tier": "live_standard", "environment": "live", "brokerAllowlist": ["justmarkets"], "connectionIds": ["330499"]},
    )
    assert locked_manifest.status_code == 423

    # 2. Unlock control-plane flags + allow file + create live broker account
    live_settings = replace(
        settings,
        fx_live_manifest_signing_enabled=True,
        broker_live_execution_enabled=True,
        broker_live_confirm_phrase="ENABLE_LIVE_TRADING",
        broker_live_allow_file=str(allow_file),
        broker_live_kill_file=str(kill_file),
    )
    monkeypatch.setattr(fx_risk_service, "settings", live_settings)
    monkeypatch.setattr(broker_service, "settings", live_settings)
    monkeypatch.setattr(broker_service, "_adapter", lambda _account, live_authorized=False: fake)
    monkeypatch.setattr(broker_service, "missing_credential_keys", lambda _account: [])

    created = client.post(
        "/api/v1/brokers/accounts",
        json={
            "alias": "JM Live 3304",
            "broker": "justmarkets",
            "platform": "mt5",
            "environment": "live",
            "server": "JustMarkets-Live",
            "credentialSecretRef": "TEST_JM_LIVE",
            "symbolMap": {"EURUSD": "EURUSD"},
            "maxOrderVolumeLots": 0.05,
            "maxOrderNotional": 500,
            "maxDailyOrders": 3,
        },
    )
    assert created.status_code == 201, created.text
    account_id = created.json()["id"]
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/check").status_code == 200

    # Missing allow file & manifest -> routing stays locked (423)
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/routing", json={"enabled": True}).status_code == 423

    # Add allow file, still missing signed live manifest -> 423
    allow_file.write_text(f"{account_id}\n", encoding="utf-8")
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/routing", json={"enabled": True}).status_code == 423

    # Live manifest without pinned connectionIds -> 422
    assert client.post(
        "/api/v1/risk/fx/manifests",
        json={"tier": "live_standard", "environment": "live", "brokerAllowlist": ["justmarkets"], "connectionIds": []},
    ).status_code == 422

    # Issue pinned signed live_standard manifest -> 201
    manifest_resp = client.post(
        "/api/v1/risk/fx/manifests",
        json={"tier": "live_standard", "environment": "live", "brokerAllowlist": ["justmarkets"], "connectionIds": [account_id]},
    )
    assert manifest_resp.status_code == 201, manifest_resp.text
    assert manifest_resp.json()["environment"] == "live"
    assert manifest_resp.json()["liveRoutingLocked"] is False

    # All 5 gates pass -> enable routing, validate, reject wrong confirmation, submit live order!
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/routing", json={"enabled": True}).status_code == 200
    validated = client.post(
        f"/api/v1/brokers/accounts/{account_id}/orders/validate",
        json={"clientOrderId": "live-web-0001", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01},
    )
    assert validated.status_code == 201, validated.text
    order_id = validated.json()["id"]

    # Wrong confirmation ("SEND DEMO ORDER") refused for live order
    assert client.post(f"/api/v1/brokers/orders/{order_id}/submit", json={"confirmation": "SEND DEMO ORDER"}).status_code == 422

    # Kill file instantly blocks live submission
    kill_file.write_text("halt\n", encoding="utf-8")
    assert client.post(f"/api/v1/brokers/orders/{order_id}/submit", json={"confirmation": "SEND LIVE ORDER"}).status_code == 423
    kill_file.unlink()

    # Submit live order with exact confirmation
    submitted = client.post(f"/api/v1/brokers/orders/{order_id}/submit", json={"confirmation": "SEND LIVE ORDER"})
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["status"] == "filled"
    assert body["externalOrderSent"] is True
    assert body["liveOrderSent"] is True
    assert body["brokerOrderId"] == "live-jm-1"
    assert fake.submit_calls == 1

    # Emergency stop blocks any subsequent live routing enable
    assert client.post("/api/v1/risk/emergency-stop").status_code == 200
    assert client.post(f"/api/v1/brokers/accounts/{account_id}/routing", json={"enabled": True}).status_code == 423

    # Audit chain remains intact
    with SessionLocal() as db:
        assert verify_audit_chain(db) is True
