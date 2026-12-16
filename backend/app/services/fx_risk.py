"""Control-plane issuance, persistence, and evaluation of signed FX risk policy manifests."""
from __future__ import annotations

import base64
import json
import math
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import func
from sqlalchemy.orm import Session

from abutron_risk_core import (
    AccountRiskState,
    OpenPositionRisk,
    OrderIntent,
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
from abutron_risk_core.instruments import UnknownInstrumentError, normalize_symbol

from ..audit import append_audit
from ..config import settings
from ..models import AuditEvent, RiskPolicyManifestRecord
from ..schemas import FxManifestIssueRequest, FxOrderEvaluateRequest
from .brokers.base import LIVE_CONFIRM_PHRASE, live_kill_switch_clear
from .risk import get_risk_policy

_KEY_LOCK = threading.Lock()
_DEV_KEYPAIR: tuple[bytes, bytes, str] | None = None
_MAX_FUTURE_SKEW_SECONDS = 5.0


class FxRiskServiceError(RuntimeError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def enforcement_mode(*, environment: str = "demo") -> str:
    """Live orders ALWAYS enforce fail-closed; ``FX_RISK_ENFORCEMENT_MODE`` applies only to demo."""
    if environment == "live":
        return "enforce"
    raw = (settings.fx_risk_enforcement_mode or "shadow").strip().lower()
    return "enforce" if raw == "enforce" else "shadow"


def _control_plane_live_routing_locked() -> bool:
    return not (
        settings.broker_live_execution_enabled
        and settings.broker_live_confirm_phrase == LIVE_CONFIRM_PHRASE
        and bool(settings.broker_live_allow_file.strip())
        and live_kill_switch_clear(settings.broker_live_kill_file)
    )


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


def _parse_iso_utc(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _positive_finite(raw: Any) -> float | None:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) and val > 0 else None


def _finite(raw: Any) -> float | None:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _load_telemetry() -> dict[str, Any]:
    raw_path = (settings.fx_risk_telemetry_file or "").strip()
    if not raw_path:
        return {}
    path = Path(raw_path)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _load_seeded_baseline(candidate_ids: set[str]) -> tuple[float | None, float | None, str | None]:
    """Load optional read-only operator-seeded watermarks ({account_id: {day_start_equity_usd, high_water_mark_usd}}).

    When ``FX_RISK_BASELINE_FILE`` is unset, returns ``(None, None, None)``. When configured,
    missing, unreadable, malformed, or invalid numeric entries return a fail-closed error string.
    """
    raw_path = (settings.fx_risk_baseline_file or "").strip()
    if not raw_path:
        return None, None, None
    path = Path(raw_path)
    if not path.is_file():
        return None, None, f"FX_RISK_BASELINE_FILE not found: {path.name}"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, None, f"FX_RISK_BASELINE_FILE is unreadable or invalid JSON ({type(exc).__name__})"
    if not isinstance(data, dict):
        return None, None, "FX_RISK_BASELINE_FILE root must be a JSON object"
    for cid in sorted(candidate_ids):
        if cid not in data:
            continue
        entry = data.get(cid)
        if not isinstance(entry, dict):
            return None, None, f"FX_RISK_BASELINE_FILE entry for {cid!r} must be a JSON object"
        day_start: float | None = None
        hwm: float | None = None
        if entry.get("day_start_equity_usd") is not None:
            raw_ds = entry.get("day_start_equity_usd")
            day_start = None if isinstance(raw_ds, bool) else _positive_finite(raw_ds)
            if day_start is None:
                return None, None, f"FX_RISK_BASELINE_FILE entry for {cid!r} has invalid day_start_equity_usd"
        if entry.get("high_water_mark_usd") is not None:
            raw_hwm = entry.get("high_water_mark_usd")
            hwm = None if isinstance(raw_hwm, bool) else _positive_finite(raw_hwm)
            if hwm is None:
                return None, None, f"FX_RISK_BASELINE_FILE entry for {cid!r} has invalid high_water_mark_usd"
        return day_start, hwm, None
    return None, None, None


def _canon_symbol(symbol: str) -> str:
    try:
        return normalize_symbol(symbol)
    except UnknownInstrumentError:
        return symbol.strip().upper()


def _symbol_telemetry(symbols_tel: dict[str, Any], symbol: str) -> dict[str, Any]:
    raw_key = symbol.strip().upper()
    if isinstance(symbols_tel.get(raw_key), dict):
        return symbols_tel[raw_key]
    canon_key = _canon_symbol(raw_key)
    if isinstance(symbols_tel.get(canon_key), dict):
        return symbols_tel[canon_key]
    return {}


def _usd_notional_and_stop_risk(
    *,
    symbol: str,
    estimated_notional: float | None,
    reference_price: float | None,
    stop_dist: float | None,
    contract_size: float | None,
    volume_lots: float,
    fx_rates: dict[str, Any],
    now: datetime,
    max_stale_seconds: float,
) -> tuple[float | None, float | None]:
    """Compute USD notional and stop-loss risk without silently treating non-USD quotes as USD."""
    sym = _canon_symbol(symbol)
    if reference_price is None or reference_price <= 0 or stop_dist is None or stop_dist <= 0:
        return None, None
    quote_notional = (
        float(estimated_notional)
        if estimated_notional is not None and estimated_notional > 0
        else (volume_lots * contract_size * reference_price if contract_size and contract_size > 0 else None)
    )
    if quote_notional is None or quote_notional <= 0:
        return None, None
    if sym.endswith("USD"):
        return quote_notional, quote_notional * (stop_dist / reference_price)
    if len(sym) == 6 and sym.startswith("USD"):
        usd_notional = quote_notional / reference_price
        return usd_notional, usd_notional * (stop_dist / reference_price)
    # Non-USD cross: require explicit, fresh quote-currency -> USD FX rate in telemetry.
    if len(sym) == 6:
        quote_ccy = sym[3:]
        rate_entry = fx_rates.get(quote_ccy)
        usd_per_quote = _positive_finite(rate_entry.get("usd_per_unit")) if isinstance(rate_entry, dict) else None
        rate_at = _parse_iso_utc(rate_entry.get("at")) if isinstance(rate_entry, dict) else None
        if usd_per_quote is not None and rate_at is not None:
            age = (now - rate_at).total_seconds()
            if -_MAX_FUTURE_SKEW_SECONDS <= age <= max_stale_seconds:
                usd_notional = quote_notional * usd_per_quote
                return usd_notional, usd_notional * (stop_dist / reference_price)
    return None, None


def get_public_key_info() -> dict:
    _, public_pem, key_id, ephemeral = _signing_keypair()
    return {
        "algorithm": "ed25519",
        "keyId": key_id,
        "publicKeyPem": public_pem.decode("ascii"),
        "ephemeral": ephemeral,
        "demoEnforcementMode": enforcement_mode(environment="demo"),
        "liveEnforcementMode": "enforce",
        "telemetryFileConfigured": bool((settings.fx_risk_telemetry_file or "").strip()),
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


def _find_matching_live_manifest(
    db: Session,
    workspace: str,
    candidate_ids: set[str],
    *,
    broker: str | None = None,
) -> tuple[RiskPolicyManifestRecord | None, str]:
    """Evaluate ONLY the single newest live manifest in the workspace (older manifests are revoked)."""
    ids = {item.strip() for item in candidate_ids if item and item.strip()}
    if not ids:
        return None, "No broker account identifier available to match a signed live manifest"
    try:
        _, public_pem, key_id, _ = _signing_keypair()
    except FxRiskServiceError as error:
        return None, error.message
    latest = (
        db.query(RiskPolicyManifestRecord)
        .filter(
            RiskPolicyManifestRecord.workspace == workspace,
            RiskPolicyManifestRecord.environment == "live",
            RiskPolicyManifestRecord.tier.in_(("live_standard", "live_cent")),
        )
        .order_by(
            RiskPolicyManifestRecord.policy_seq.desc(),
            RiskPolicyManifestRecord.created_at.desc(),
            RiskPolicyManifestRecord.id.desc(),
        )
        .first()
    )
    if latest is None:
        return None, "No active signed live risk policy manifest exists for workspace"
    signed = _record_to_signed(latest)
    now = datetime.now(timezone.utc)
    ok, _code, msg = verify_manifest(signed, {key_id: public_pem}, now=now, min_policy_seq=latest.policy_seq)
    if not ok:
        return None, f"Latest live manifest {latest.id} failed verification: {msg}"
    pinned = set(signed.manifest.scope.connection_ids)
    if not (pinned & ids):
        return None, f"Latest live manifest {latest.id} (seq={latest.policy_seq}) does not pin this account; older policies are revoked"
    broker_norm = broker.strip().lower() if broker else None
    if broker_norm and broker_norm not in {b.strip().lower() for b in signed.manifest.scope.broker_allowlist}:
        return None, f"Latest live manifest {latest.id} (seq={latest.policy_seq}) does not allow broker {broker_norm!r}"
    return latest, latest.id


def verify_active_live_manifest(
    db: Session,
    workspace: str,
    candidate_ids: set[str],
    *,
    broker: str | None = None,
) -> tuple[bool, str]:
    """Verify an unexpired, valid Ed25519-signed live manifest pins one of ``candidate_ids`` (and ``broker``)."""
    record, detail = _find_matching_live_manifest(db, workspace, candidate_ids, broker=broker)
    return (record is not None), detail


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
    seq_query = db.query(func.max(RiskPolicyManifestRecord.policy_seq)).filter(
        RiskPolicyManifestRecord.workspace == workspace,
    )
    if payload.environment == "live":
        # Workspace-wide monotonic live sequence so any newer live policy strictly supersedes older ones across tiers.
        seq_query = seq_query.filter(RiskPolicyManifestRecord.environment == "live")
    else:
        seq_query = seq_query.filter(RiskPolicyManifestRecord.tier == payload.tier)
    current_max_seq = seq_query.scalar()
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


def _observed_equity_watermarks(
    db: Session,
    workspace: str,
    candidate_ids: set[str],
    *,
    account_currency: str,
    usd_per_ccy: float,
    now: datetime,
    broker_balance_deals: list[tuple[datetime, float]] | None = None,
) -> tuple[float | None, float | None]:
    """Derive tamper-resistant equity watermarks from immutable ``broker.connection_succeeded`` audit events.

    ``broker_balance_deals`` holds broker-verified ``(deal_at_utc, amount_usd)`` entries from today's
    deal history so deposits recorded before ``today_obs[0]`` are not double-counted when computing
    the daily loss percentage.
    """
    ids = {item.strip() for item in candidate_ids if item and item.strip()}
    if not ids:
        return None, None
    events = (
        db.query(AuditEvent)
        .filter(
            AuditEvent.workspace == workspace,
            AuditEvent.event_type == "broker.connection_succeeded",
        )
        .order_by(AuditEvent.created_at.asc(), AuditEvent.id.asc())
        .all()
    )
    today_start = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    ccy = account_currency.strip().upper()
    deals = broker_balance_deals or []
    prior_obs: list[float] = []
    today_raw_obs: list[float] = []
    today_adj_obs: list[float] = []
    for ev in events:
        payload = ev.payload if isinstance(ev.payload, dict) else {}
        ev_acct = str(payload.get("account_id") or "").strip()
        if ev.run_id not in ids and ev_acct not in ids:
            continue
        ev_ccy = str(payload.get("currency") or "USD").strip().upper()
        if ev_ccy != ccy:
            continue
        raw_val = _positive_finite(payload.get("equity")) or _positive_finite(payload.get("balance"))
        if raw_val is None:
            continue
        eq_usd = raw_val * usd_per_ccy
        ev_at = ev.created_at.astimezone(timezone.utc) if ev.created_at.tzinfo else ev.created_at.replace(tzinfo=timezone.utc)
        if ev_at < today_start:
            prior_obs.append(eq_usd)
        else:
            today_raw_obs.append(eq_usd)
            cf_before = sum(amt for d_at, amt in deals if d_at <= ev_at)
            adj_eq = eq_usd - cf_before
            if adj_eq > 0:
                today_adj_obs.append(adj_eq)
    all_obs = prior_obs + today_raw_obs
    if not all_obs:
        return None, None
    observed_hwm = max(all_obs)
    day_candidates: list[float] = []
    if prior_obs:
        day_candidates.append(prior_obs[-1])
    if today_adj_obs:
        day_candidates.append(today_adj_obs[0])
    return (max(day_candidates) if day_candidates else None), observed_hwm


def _deny_result(
    db: Session,
    *,
    actor: str,
    workspace: str,
    order_id: str,
    stage: str,
    environment: str,
    mode: str,
    sub_code: str,
    reason: str,
    manifest_id: str | None,
    now: datetime,
    evaluated: bool = False,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "evaluated": evaluated,
        "stage": stage,
        "environment": environment,
        "enforcementMode": mode,
        "decision": "DENY" if mode == "enforce" else "WOULD_DENY",
        "wouldBlock": True,
        "subCode": sub_code,
        "reason": reason,
        "manifestId": manifest_id,
        "evaluatedAt": now.isoformat(),
    }
    append_audit(db, "broker.order_risk_evaluated", actor, order_id, result, workspace=workspace)
    return result


def evaluate_broker_order_risk(
    db: Session,
    *,
    workspace: str,
    actor: str,
    account_id: str,
    candidate_ids: set[str] | None = None,
    broker: str,
    environment: str,
    account_currency: str,
    account_balance: float | None,
    account_equity: float | None = None,
    snapshot_at: datetime | None,
    order_id: str,
    client_order_id: str,
    symbol: str,
    side: str,
    volume_lots: float,
    reference_price: float | None,
    estimated_notional: float | None,
    bid: float | None,
    ask: float | None,
    stop_loss: float,
    daily_orders_count: int,
    strategies_paused: bool,
    stage: str,
    validation_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run ``abutron_risk_core.evaluate_order_intent`` on every broker order validate/submit.

    **Live orders always run in ``enforce`` mode (fail-closed)** — ``FX_RISK_ENFORCEMENT_MODE=shadow``
    applies only to demo orders. Real telemetry is sourced from ``validation_metadata`` (MT5 D1 bars
    and ``positions_get``) and ``FX_RISK_TELEMETRY_FILE`` (news blackout, volatility fallback, equity
    watermarks, open positions, and FX conversion rates). Missing or stale required fields deny.
    """
    is_live = environment == "live"
    mode = enforcement_mode(environment=environment)
    now = datetime.now(timezone.utc)
    if is_live:
        ids = candidate_ids or {account_id}
        latest, detail = _find_matching_live_manifest(db, workspace, ids, broker=broker)
        missing_reason = detail
    else:
        latest = (
            db.query(RiskPolicyManifestRecord)
            .filter(
                RiskPolicyManifestRecord.workspace == workspace,
                RiskPolicyManifestRecord.environment == "demo",
                RiskPolicyManifestRecord.tier == "demo",
            )
            .order_by(RiskPolicyManifestRecord.policy_seq.desc())
            .first()
        )
        missing_reason = "No signed demo FX risk policy manifest issued for workspace"

    if latest is None:
        return _deny_result(
            db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
            environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
            reason=missing_reason, manifest_id=None, now=now,
        )

    try:
        _, public_pem, key_id, _ = _signing_keypair()
    except FxRiskServiceError as error:
        return _deny_result(
            db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
            environment=environment, mode=mode, sub_code="ERR_POLICY_SIGNATURE_INVALID",
            reason=error.message, manifest_id=latest.id, now=now,
        )

    signed = _record_to_signed(latest)
    max_stale = signed.manifest.volatility_scaling.stale_feed_max_seconds
    vmeta = validation_metadata if isinstance(validation_metadata, dict) else {}
    telemetry = _load_telemetry()
    symbols_tel = telemetry.get("symbols") if isinstance(telemetry.get("symbols"), dict) else {}
    accounts_tel = telemetry.get("accounts") if isinstance(telemetry.get("accounts"), dict) else {}
    fx_rates = telemetry.get("fx_rates") if isinstance(telemetry.get("fx_rates"), dict) else {}

    acct_tel: dict[str, Any] = {}
    for cid in sorted(candidate_ids or {account_id}):
        if isinstance(accounts_tel.get(cid), dict):
            acct_tel = accounts_tel[cid]
            break

    ccy = (account_currency or "USD").strip().upper()
    raw_equity = _positive_finite(account_equity) or _positive_finite(account_balance)
    if raw_equity is None:
        if is_live:
            return _deny_result(
                db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
                environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
                reason="Live broker account equity/balance is unavailable", manifest_id=latest.id, now=now,
            )
        raw_equity = 1.0

    fx_at: datetime | None = None
    usd_per_ccy = 1.0
    if ccy == "USD":
        equity_usd = raw_equity
    else:
        fx_entry = fx_rates.get(ccy)
        fx_rate_val = _positive_finite(fx_entry.get("usd_per_unit")) if isinstance(fx_entry, dict) else None
        fx_at = _parse_iso_utc(fx_entry.get("at")) if isinstance(fx_entry, dict) else None
        if fx_rate_val is None or fx_at is None:
            return _deny_result(
                db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
                environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
                reason=f"Missing FX conversion rate/timestamp for non-USD account currency {ccy}",
                manifest_id=latest.id, now=now,
            )
        usd_per_ccy = fx_rate_val
        equity_usd = raw_equity * usd_per_ccy

    # Cross-check telemetry equity if explicitly supplied.
    tel_equity = _positive_finite(acct_tel.get("equity_usd"))
    if is_live and tel_equity is not None and abs(tel_equity - equity_usd) / max(equity_usd, 1.0) > 0.01:
        return _deny_result(
            db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
            environment=environment, mode=mode, sub_code="ERR_ACCOUNT_MISMATCH",
            reason=f"Telemetry equity_usd ({tel_equity:.2f}) disagrees with broker snapshot ({equity_usd:.2f})",
            manifest_id=latest.id, now=now,
        )

    if is_live and vmeta.get("historyDealsUnknown"):
        return _deny_result(
            db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
            environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
            reason="Broker-verified daily deal history is unavailable; cannot verify starting balance or cash flows",
            manifest_id=latest.id, now=now,
        )

    broker_balance_deals: list[tuple[datetime, float]] = []
    raw_balance_deals = vmeta.get("historyBalanceDeals")
    if isinstance(raw_balance_deals, list):
        for deal_entry in raw_balance_deals:
            if not isinstance(deal_entry, dict):
                if is_live:
                    return _deny_result(
                        db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
                        environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
                        reason="Malformed historyBalanceDeals entry from broker adapter",
                        manifest_id=latest.id, now=now,
                    )
                continue
            d_at = _parse_iso_utc(deal_entry.get("at"))
            raw_amt = deal_entry.get("amount")
            d_amt = None if isinstance(raw_amt, bool) else _finite(raw_amt)
            if d_at is None or d_amt is None:
                if is_live:
                    return _deny_result(
                        db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
                        environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
                        reason="Broker balance deal lacks valid timestamp or finite amount",
                        manifest_id=latest.id, now=now,
                    )
                continue
            broker_balance_deals.append((d_at, d_amt * usd_per_ccy))

    day_start_eq = _positive_finite(acct_tel.get("day_start_equity_usd"))
    hwm_eq = _positive_finite(acct_tel.get("high_water_mark_usd"))
    raw_net_flows = _finite(acct_tel.get("net_cash_flows_today_usd")) or 0.0
    hist_flows_raw = _finite(vmeta.get("historyNetCashFlowsToday"))
    hist_flows_usd = hist_flows_raw * usd_per_ccy if hist_flows_raw is not None else None
    # Unverified negative cash flows (withdrawals) could mask a trading loss; clamp unverified telemetry >= 0 on live.
    net_flows = max(0.0, raw_net_flows) if is_live else raw_net_flows
    if hist_flows_usd is not None and hist_flows_usd > 0:
        net_flows = max(net_flows, hist_flows_usd)
    observed_day_start, observed_hwm = _observed_equity_watermarks(
        db, workspace, candidate_ids or {account_id}, account_currency=ccy, usd_per_ccy=usd_per_ccy, now=now,
        broker_balance_deals=broker_balance_deals,
    )
    if day_start_eq is None or hwm_eq is None:
        if is_live:
            return _deny_result(
                db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
                environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
                reason="Missing day_start_equity_usd or high_water_mark_usd telemetry for live account",
                manifest_id=latest.id, now=now,
            )
        day_start_eq = equity_usd
        hwm_eq = equity_usd
    # Ratchet against immutable broker-observed watermarks, operator-seeded baseline, and MT5 deal history
    # so neither a tampered data file nor an early loss before first connection can erase losses.
    seeded_day_start, seeded_hwm, baseline_err = _load_seeded_baseline(candidate_ids or {account_id})
    if baseline_err is not None:
        return _deny_result(
            db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
            environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
            reason=baseline_err, manifest_id=latest.id, now=now,
        )
    hist_start_raw = _positive_finite(vmeta.get("historyDayStartBalance"))
    hist_day_start_usd = hist_start_raw * usd_per_ccy if hist_start_raw is not None else None
    if observed_day_start is not None:
        day_start_eq = max(day_start_eq, observed_day_start)
    if seeded_day_start is not None:
        day_start_eq = max(day_start_eq, seeded_day_start)
    if hist_day_start_usd is not None:
        day_start_eq = max(day_start_eq, hist_day_start_usd)
    if observed_hwm is not None:
        hwm_eq = max(hwm_eq, observed_hwm)
    if seeded_hwm is not None:
        hwm_eq = max(hwm_eq, seeded_hwm)
    if hist_day_start_usd is not None:
        hwm_eq = max(hwm_eq, hist_day_start_usd)

    # On live orders, broker-verified positions AND pending orders are mandatory.
    # Telemetry file alone can NEVER vouch for "no open positions" (covers cTrader and MT5 read failures).
    broker_pos: list[Any] | None = vmeta["openPositions"] if isinstance(vmeta.get("openPositions"), list) else None
    broker_pending: list[Any] | None = vmeta["pendingOrders"] if isinstance(vmeta.get("pendingOrders"), list) else None
    tel_pos: list[Any] | None = acct_tel["open_positions"] if isinstance(acct_tel.get("open_positions"), list) else None

    if is_live and (vmeta.get("openPositionsUnknown") or broker_pos is None):
        return _deny_result(
            db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
            environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
            reason="Broker-verified open positions are unavailable; telemetry file cannot replace live broker positions",
            manifest_id=latest.id, now=now,
        )
    if is_live and (vmeta.get("pendingOrdersUnknown") or broker_pending is None):
        return _deny_result(
            db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
            environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
            reason="Broker-verified pending orders are unavailable; cannot verify aggregate live open exposure",
            manifest_id=latest.id, now=now,
        )

    pending_list = broker_pending if broker_pending is not None else []
    raw_positions: list[Any] | None = None
    if broker_pos is not None:
        if tel_pos is not None and len(tel_pos) < len(broker_pos):
            return _deny_result(
                db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
                environment=environment, mode=mode, sub_code="ERR_ACCOUNT_MISMATCH",
                reason=f"Telemetry open_positions ({len(tel_pos)}) under-reports broker positions ({len(broker_pos)})",
                manifest_id=latest.id, now=now,
            )
        # Broker ground truth cannot be replaced by telemetry entries.
        raw_positions = [*broker_pos, *pending_list]
    elif tel_pos is not None:
        raw_positions = [*tel_pos, *pending_list]
    elif pending_list and not is_live:
        raw_positions = list(pending_list)

    if raw_positions is None and is_live:
        return _deny_result(
            db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
            environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
            reason="Missing verified open_positions list from broker adapter or FX_RISK_TELEMETRY_FILE",
            manifest_id=latest.id, now=now,
        )
    open_positions: list[OpenPositionRisk] = []
    for item in raw_positions or []:
        if not isinstance(item, dict):
            return _deny_result(
                db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
                environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
                reason="Malformed open_positions entry in telemetry", manifest_id=latest.id, now=now,
            )
        pos_sym = str(item.get("symbol") or "").upper()
        pos_notional = _positive_finite(item.get("notional_usd"))
        pos_vol_lots = _positive_finite(item.get("volume_lots"))
        if not pos_sym or pos_notional is None or pos_vol_lots is None:
            return _deny_result(
                db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
                environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
                reason=f"Open position {pos_sym or '?'} lacks verified symbol/volume/notional_usd",
                manifest_id=latest.id, now=now,
            )
        sym_entry = _symbol_telemetry(symbols_tel, pos_sym)
        pos_p90 = _positive_finite(item.get("p90_daily_vol")) or _positive_finite(sym_entry.get("p90_daily_vol"))
        pos_stop_risk = _finite(item.get("stop_risk_usd"))
        open_positions.append(
            OpenPositionRisk(
                symbol=pos_sym,
                side="sell" if str(item.get("side", "buy")).lower() == "sell" else "buy",
                volume_lots=pos_vol_lots,
                notional_usd=pos_notional,
                stop_risk_usd=pos_stop_risk if pos_stop_risk is not None and pos_stop_risk >= 0 else None,
                p90_daily_vol=pos_p90,
                magic=int(item.get("magic") or 0),
            )
        )

    # News blackout status requires an explicit boolean AND fresh news_at timestamp.
    news_blackout: bool | None = None
    news_reason: str | None = None
    raw_news = telemetry.get("news_blackout_active")
    if isinstance(raw_news, bool):
        news_at = _parse_iso_utc(telemetry.get("news_at"))
        if news_at is not None:
            news_age = (now - news_at).total_seconds()
            if news_age > max_stale or news_age < -_MAX_FUTURE_SKEW_SECONDS:
                return _deny_result(
                    db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
                    environment=environment, mode=mode, sub_code="ERR_STALE_MARKET_OR_ACCOUNT_FEED",
                    reason=f"news_at telemetry is stale or future-dated ({news_age:.1f}s; max {max_stale}s)",
                    manifest_id=latest.id, now=now,
                )
            news_blackout = raw_news
            news_reason = str(telemetry.get("news_reason")) if telemetry.get("news_reason") else None

    # Volatility: prefer adapter-computed D1 p90_daily_vol, else FX_RISK_TELEMETRY_FILE symbols[SYM].
    sym_upper = symbol.upper()
    sym_tel = _symbol_telemetry(symbols_tel, sym_upper)
    p90_daily_vol = _positive_finite(vmeta.get("p90DailyVol"))
    vol_at = _parse_iso_utc(vmeta.get("volAt"))
    if p90_daily_vol is None or vol_at is None:
        p90_daily_vol = _positive_finite(sym_tel.get("p90_daily_vol"))
        vol_at = _parse_iso_utc(sym_tel.get("vol_at"))

    # Reject missing/negative/invalid broker UTC offsets as defense-in-depth so stale quotes cannot look fresh.
    if is_live and (
        vmeta.get("quoteTimestampBasis") == "mt5-tick-time-assume-utc"
        or vmeta.get("serverUtcOffsetConfigured") is False
    ):
        return _deny_result(
            db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
            environment=environment, mode=mode, sub_code="ERR_MISSING_REQUIRED_INPUT",
            reason="SERVER_UTC_OFFSET_SECONDS must be explicitly configured for live MT5 accounts",
            manifest_id=latest.id, now=now,
        )
    raw_utc_offset = vmeta.get("serverUtcOffsetSeconds")
    if raw_utc_offset is not None:
        offset_val = _finite(raw_utc_offset)
        if offset_val is None or offset_val < 0 or offset_val > 14 * 3600:
            return _deny_result(
                db, actor=actor, workspace=workspace, order_id=order_id, stage=stage,
                environment=environment, mode=mode, sub_code="ERR_STALE_MARKET_OR_ACCOUNT_FEED",
                reason=f"Invalid serverUtcOffsetSeconds ({raw_utc_offset}); must be in [0, 50400]",
                manifest_id=latest.id, now=now,
            )

    # Never fabricate quote_at when the broker adapter omits it; missing quote_at fails closed.
    quote_at = _parse_iso_utc(vmeta.get("quoteAt"))
    checked_at = snapshot_at.astimezone(timezone.utc) if snapshot_at and snapshot_at.tzinfo else (snapshot_at.replace(tzinfo=timezone.utc) if snapshot_at else now)
    stop_dist = abs(reference_price - stop_loss) if reference_price is not None and reference_price > 0 else None
    spread = (ask - bid) if bid is not None and ask is not None and ask >= bid else None
    notional_usd, stop_risk_usd = _usd_notional_and_stop_risk(
        symbol=sym_upper,
        estimated_notional=estimated_notional,
        reference_price=reference_price,
        stop_dist=stop_dist,
        contract_size=_positive_finite(vmeta.get("contractSize")),
        volume_lots=volume_lots,
        fx_rates=fx_rates,
        now=now,
        max_stale_seconds=max_stale,
    )

    state = AccountRiskState(
        connection_id=account_id,
        broker=broker,
        environment="live" if is_live else "demo",
        account_currency=ccy,
        account_currency_fx_at=fx_at,
        equity_usd=equity_usd,
        day_start_equity_usd=day_start_eq,
        high_water_mark_usd=hwm_eq,
        net_cash_flows_today_usd=net_flows,
        snapshot_at=checked_at,
        open_positions=open_positions,
        daily_orders_count=daily_orders_count,
        kill_switch_active=strategies_paused,
        market_open=True,
        news_blackout_active=news_blackout,
        news_reason=news_reason,
    )
    intent = OrderIntent(
        client_order_id=client_order_id,
        connection_id=account_id,
        broker=broker,
        environment="live" if is_live else "demo",
        symbol=sym_upper,
        side=side,  # type: ignore[arg-type]
        volume_lots=volume_lots,
        volume_min_lots=_positive_finite(vmeta.get("volumeMin")),
        notional_usd=notional_usd if notional_usd and notional_usd > 0 else 1.0,
        stop_loss_risk_usd=stop_risk_usd,
        stop_distance=stop_dist,
        spread=spread,
        p90_daily_vol=p90_daily_vol,
        quote_at=quote_at,
        vol_at=vol_at,
    )
    allow_live_eval = is_live and not _control_plane_live_routing_locked()
    verdict = evaluate_order_intent(
        signed,
        intent,
        state,
        {key_id: public_pem},
        now=now,
        min_policy_seq=latest.policy_seq,
        allow_live=allow_live_eval,
    )
    result = {
        "evaluated": True,
        "stage": stage,
        "environment": environment,
        "enforcementMode": mode,
        "decision": verdict.decision if mode == "enforce" else ("WOULD_ALLOW" if verdict.allowed else "WOULD_DENY"),
        "wouldBlock": not verdict.allowed,
        "subCode": verdict.sub_code.value if verdict.sub_code else None,
        "reason": verdict.reason,
        "policyVersion": verdict.policy_version,
        "policySeq": verdict.policy_seq,
        "manifestId": latest.id,
        "equityUsedUsd": equity_usd,
        "dayStartEquityUsedUsd": day_start_eq,
        "hwmEquityUsedUsd": hwm_eq,
        "observedDayStartEquityUsd": observed_day_start,
        "observedHwmEquityUsd": observed_hwm,
        "evaluatedAt": now.isoformat(),
    }
    append_audit(db, "broker.order_risk_evaluated", actor, order_id, result, workspace=workspace)
    return result
