"""Control-plane issuance, persistence, and evaluation of signed FX risk policy manifests."""
from __future__ import annotations

import base64
import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import func
from sqlalchemy.orm import Session

from abutron_risk_core import (
    RiskPolicyManifest,
    RiskPolicyScope,
    SignedRiskPolicyManifest,
    default_exposure_buckets,
    evaluate_order_intent,
    generate_ed25519_keypair,
    public_key_id,
    sign_manifest,
    tier_account_limits,
    tier_volatility_config,
    verify_manifest,
)

from ..audit import append_audit
from ..config import settings
from ..models import RiskPolicyManifestRecord
from ..schemas import FxManifestIssueRequest, FxOrderEvaluateRequest
from .brokers.base import LIVE_CONFIRM_PHRASE
from .risk import get_risk_policy

_KEY_LOCK = threading.Lock()
_DEV_KEYPAIR: tuple[bytes, bytes, str] | None = None


class FxRiskServiceError(RuntimeError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _decode_private_key_pem(raw_value: str) -> bytes:
    cleaned = raw_value.strip()
    if "BEGIN PRIVATE KEY" in cleaned:
        return cleaned.replace("\\n", "\n").encode("utf-8")
    try:
        decoded = base64.b64decode(cleaned.encode("ascii"), validate=True)
    except Exception as exc:
        raise FxRiskServiceError(500, "FX_RISK_SIGNING_PRIVATE_KEY_PEM must be PEM text or base64-encoded PEM") from exc
    if b"BEGIN PRIVATE KEY" not in decoded:
        raise FxRiskServiceError(500, "Decoded FX_RISK_SIGNING_PRIVATE_KEY_PEM is not a valid PKCS8 private key")
    return decoded


def _signing_keypair() -> tuple[bytes, bytes, str, bool]:
    """Return ``(private_pem, public_pem, key_id, is_ephemeral)``.

    Production deployments MUST configure ``FX_RISK_SIGNING_PRIVATE_KEY_PEM``;
    non-production environments fall back to an explicit process-local ephemeral key.
    """
    global _DEV_KEYPAIR
    configured = settings.fx_risk_signing_private_key_pem
    if configured:
        private_pem = _decode_private_key_pem(configured)
        private_key = serialization.load_pem_private_key(private_pem, password=None)
        if not isinstance(private_key, Ed25519PrivateKey):
            raise FxRiskServiceError(500, "FX_RISK_SIGNING_PRIVATE_KEY_PEM must be an Ed25519 private key")
        public_pem = private_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        return private_pem, public_pem, public_key_id(public_pem), False

    if settings.environment.lower() == "production":
        raise FxRiskServiceError(503, "FX_RISK_SIGNING_PRIVATE_KEY_PEM is required in production")

    with _KEY_LOCK:
        if _DEV_KEYPAIR is None:
            _DEV_KEYPAIR = generate_ed25519_keypair()
        private_pem, public_pem, key_id = _DEV_KEYPAIR
        return private_pem, public_pem, key_id, True


def reset_ephemeral_keypair_for_tests() -> None:
    global _DEV_KEYPAIR
    with _KEY_LOCK:
        _DEV_KEYPAIR = None


def _control_plane_live_routing_locked() -> bool:
    return not (
        settings.broker_live_execution_enabled
        and settings.broker_live_confirm_phrase == LIVE_CONFIRM_PHRASE
    )


def get_public_key_info() -> dict:
    _, public_pem, key_id, ephemeral = _signing_keypair()
    return {
        "algorithm": "ed25519",
        "keyId": key_id,
        "publicKeyPem": public_pem.decode("ascii"),
        "ephemeral": ephemeral,
        "liveManifestSigningEnabled": settings.fx_live_manifest_signing_enabled,
        "liveRoutingLocked": _control_plane_live_routing_locked(),
    }


def serialize_manifest_record(record: RiskPolicyManifestRecord, *, ephemeral: bool | None = None) -> dict:
    return {
        "id": record.id,
        "workspace": record.workspace,
        "tier": record.tier,
        "environment": record.environment,
        "policyVersion": record.policy_version,
        "policySeq": record.policy_seq,
        "algorithm": "ed25519",
        "keyId": record.key_id,
        "payloadSha256": record.payload_sha256,
        "signatureB64": record.signature_b64,
        "manifest": record.manifest_json,
        "issuedAt": record.issued_at,
        "expiresAt": record.expires_at,
        "createdBy": record.created_by,
        "createdAt": record.created_at,
        "liveRoutingLocked": _control_plane_live_routing_locked(),
        **({"ephemeralSigningKey": ephemeral} if ephemeral is not None else {}),
    }


def _record_to_signed(record: RiskPolicyManifestRecord) -> SignedRiskPolicyManifest:
    return SignedRiskPolicyManifest(
        manifest=RiskPolicyManifest.model_validate(record.manifest_json),
        algorithm="ed25519",
        key_id=record.key_id,
        payload_sha256=record.payload_sha256,
        signature_b64=record.signature_b64,
    )


def list_manifests(db: Session, workspace: str, tier: str | None = None, limit: int = 50) -> list[RiskPolicyManifestRecord]:
    query = db.query(RiskPolicyManifestRecord).filter(RiskPolicyManifestRecord.workspace == workspace)
    if tier:
        query = query.filter(RiskPolicyManifestRecord.tier == tier)
    return query.order_by(RiskPolicyManifestRecord.policy_seq.desc(), RiskPolicyManifestRecord.created_at.desc()).limit(limit).all()


def verify_active_live_manifest(db: Session, workspace: str, candidate_ids: set[str]) -> tuple[bool, str]:
    """Verify an unexpired, valid Ed25519-signed live manifest pins one of ``candidate_ids``."""
    ids = {item.strip() for item in candidate_ids if item and item.strip()}
    if not ids:
        return False, "No broker account identifier available to match a signed live manifest"
    try:
        _, public_pem, key_id, _ = _signing_keypair()
    except FxRiskServiceError as error:
        return False, error.message
    records = (
        db.query(RiskPolicyManifestRecord)
        .filter(
            RiskPolicyManifestRecord.workspace == workspace,
            RiskPolicyManifestRecord.environment == "live",
            RiskPolicyManifestRecord.tier.in_(("live_standard", "live_cent")),
        )
        .order_by(RiskPolicyManifestRecord.policy_seq.desc(), RiskPolicyManifestRecord.created_at.desc())
        .limit(20)
        .all()
    )
    now = datetime.now(timezone.utc)
    for record in records:
        signed = _record_to_signed(record)
        pinned = set(signed.manifest.scope.connection_ids)
        if not (pinned & ids):
            continue
        ok, _code, msg = verify_manifest(signed, {key_id: public_pem}, now=now)
        if ok:
            return True, record.id
        return False, f"Latest pinned live manifest {record.id} failed verification: {msg}"
    return False, "No active signed live risk policy manifest pins this account"


def issue_manifest(
    db: Session,
    workspace: str,
    actor: str,
    payload: FxManifestIssueRequest,
) -> tuple[RiskPolicyManifestRecord, bool]:
    if payload.environment == "live":
        if not settings.fx_live_manifest_signing_enabled:
            raise FxRiskServiceError(423, "FX_LIVE_MANIFEST_SIGNING_ENABLED is off; live manifest signing is locked")
        if payload.tier not in ("live_standard", "live_cent"):
            raise FxRiskServiceError(422, f"Live manifests require tier 'live_standard' or 'live_cent' (got {payload.tier!r})")
        if not any(cid.strip() for cid in payload.connection_ids):
            raise FxRiskServiceError(422, "Live manifests must explicitly pin at least one connectionId")

    policy = get_risk_policy(db, workspace)
    limits = payload.account_limits or tier_account_limits(payload.tier)

    # Control-plane RiskPolicy acts as an upper ceiling; manifests cannot loosen it.
    if limits.max_drawdown_pct > policy.max_drawdown:
        raise FxRiskServiceError(
            422,
            f"max_drawdown_pct ({limits.max_drawdown_pct}%) exceeds workspace RiskPolicy ceiling ({policy.max_drawdown}%)",
        )
    if limits.max_daily_loss_pct > policy.max_daily_loss:
        raise FxRiskServiceError(
            422,
            f"max_daily_loss_pct ({limits.max_daily_loss_pct}%) exceeds workspace RiskPolicy ceiling ({policy.max_daily_loss}%)",
        )

    private_pem, _, key_id, ephemeral = _signing_keypair()
    current_max_seq = (
        db.query(func.max(RiskPolicyManifestRecord.policy_seq))
        .filter(RiskPolicyManifestRecord.workspace == workspace, RiskPolicyManifestRecord.tier == payload.tier)
        .scalar()
    )
    next_seq = int(current_max_seq or 0) + 1
    issued_at = datetime.now(timezone.utc)
    ttl_hours = payload.ttl_hours if payload.ttl_hours is not None else max(1, min(168, settings.fx_risk_manifest_ttl_hours))
    expires_at = issued_at + timedelta(hours=ttl_hours)

    manifest = RiskPolicyManifest(
        policy_version=f"{workspace}-{payload.tier}-v{next_seq}",
        policy_seq=next_seq,
        issued_at=issued_at,
        expires_at=expires_at,
        scope=RiskPolicyScope(
            workspace=workspace,
            tier=payload.tier,
            environment=payload.environment,
            broker_allowlist=payload.broker_allowlist,
            connection_ids=payload.connection_ids,
        ),
        account_limits=limits,
        exposure_buckets=payload.exposure_buckets or default_exposure_buckets(),
        volatility_scaling=payload.volatility_scaling or tier_volatility_config(payload.tier),
        instrument_overrides=payload.instrument_overrides,
    )
    signed = sign_manifest(manifest, private_pem, key_id=key_id)

    record = RiskPolicyManifestRecord(
        id=f"fxpol_{uuid4().hex[:16]}",
        workspace=workspace,
        tier=payload.tier,
        environment=payload.environment,
        policy_version=manifest.policy_version,
        policy_seq=manifest.policy_seq,
        key_id=signed.key_id,
        payload_sha256=signed.payload_sha256,
        manifest_json=manifest.model_dump(mode="json"),
        signature_b64=signed.signature_b64,
        issued_at=issued_at,
        expires_at=expires_at,
        created_by=actor,
    )
    db.add(record)
    db.flush()
    append_audit(
        db,
        "risk.fx_manifest_issued",
        actor,
        record.id,
        payload={
            "tier": record.tier,
            "environment": record.environment,
            "policy_version": record.policy_version,
            "policy_seq": record.policy_seq,
            "key_id": record.key_id,
            "payload_sha256": record.payload_sha256,
            "pinned_connection_ids": manifest.scope.connection_ids,
            "max_risk_per_trade_pct": limits.max_risk_per_trade_pct,
            "max_aggregate_open_risk_pct": limits.max_aggregate_open_risk_pct,
            "max_daily_loss_pct": limits.max_daily_loss_pct,
            "max_drawdown_pct": limits.max_drawdown_pct,
            "ephemeral_signing_key": ephemeral,
            "external_order_sent": False,
        },
        workspace=workspace,
    )
    return record, ephemeral


def evaluate_intent(
    db: Session,
    workspace: str,
    actor: str,
    payload: FxOrderEvaluateRequest,
) -> dict:
    _, public_pem, key_id, ephemeral = _signing_keypair()
    latest = (
        db.query(RiskPolicyManifestRecord)
        .filter(RiskPolicyManifestRecord.workspace == workspace, RiskPolicyManifestRecord.tier == payload.tier)
        .order_by(RiskPolicyManifestRecord.policy_seq.desc())
        .first()
    )
    if latest is None:
        raise FxRiskServiceError(404, f"No signed FX risk policy manifest exists for tier {payload.tier!r}")

    if payload.manifest_id:
        record = db.get(RiskPolicyManifestRecord, payload.manifest_id)
        if record is None or record.workspace != workspace:
            raise FxRiskServiceError(404, "FX risk policy manifest not found")
        if record.tier != payload.tier:
            raise FxRiskServiceError(422, f"Manifest tier {record.tier!r} does not match requested tier {payload.tier!r}")
    else:
        record = latest

    policy = get_risk_policy(db, workspace)
    effective_state = payload.state.model_copy(
        update={"kill_switch_active": payload.state.kill_switch_active or bool(policy.strategies_paused)}
    )
    signed = _record_to_signed(record)
    allow_live_eval = record.environment == "live" and not _control_plane_live_routing_locked()
    verdict = evaluate_order_intent(
        signed,
        payload.intent,
        effective_state,
        {key_id: public_pem},
        min_policy_seq=latest.policy_seq,
        allow_live=allow_live_eval,
    )
    append_audit(
        db,
        "risk.fx_order_evaluated",
        actor,
        record.id,
        payload={
            "client_order_id": payload.intent.client_order_id,
            "symbol": payload.intent.symbol,
            "side": payload.intent.side,
            "tier": payload.tier,
            "policy_version": verdict.policy_version,
            "policy_seq": verdict.policy_seq,
            "decision": verdict.decision,
            "sub_code": verdict.sub_code.value if verdict.sub_code else None,
            "external_order_sent": False,
        },
        workspace=workspace,
    )
    return {
        "verdict": verdict.model_dump(mode="json"),
        "manifestId": record.id,
        "externalOrderSent": False,
        "liveRoutingLocked": not allow_live_eval if record.environment == "live" else _control_plane_live_routing_locked(),
        "ephemeralSigningKey": ephemeral,
    }
