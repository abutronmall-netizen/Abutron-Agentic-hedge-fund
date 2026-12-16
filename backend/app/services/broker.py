from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..audit import append_audit
from ..config import settings
from ..models import BrokerAccount, BrokerOrder, RiskPolicy
from ..schemas import BrokerAccountInput, BrokerOrderValidate
from .brokers import BrokerConnectionConfig, create_broker_adapter
from .brokers.base import (
    LIVE_CONFIRM_PHRASE,
    LIVE_LOCK_REASON,
    BrokerError,
    BrokerOrderRequest,
    assert_live_routing_locked,
    live_kill_switch_clear,
    require_stop_loss,
)
from .notifications import notify

TERMINAL_ORDER_STATUSES = {"filled", "rejected", "cancelled", "failed", "blocked", "validation_failed"}
CREDENTIAL_KEYS = {"mt5": ("LOGIN", "PASSWORD"), "ctrader": ("CLIENT_ID", "CLIENT_SECRET", "ACCESS_TOKEN", "ACCOUNT_ID")}


class BrokerServiceError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _account_config(account: BrokerAccount, *, live_authorized: bool = False) -> BrokerConnectionConfig:
    return BrokerConnectionConfig(
        id=account.id, workspace=account.workspace, alias=account.alias, broker=account.broker,
        platform=account.platform, environment=account.environment, server=account.server,
        credential_secret_ref=account.credential_secret_ref, symbol_map=dict(account.symbol_map or {}),
        live_execution_authorized=live_authorized,
    )


def server_live_routing_configured() -> bool:
    return bool(
        settings.broker_live_execution_enabled
        and settings.broker_live_confirm_phrase == LIVE_CONFIRM_PHRASE
        and settings.broker_live_allow_file.strip()
        and live_kill_switch_clear(settings.broker_live_kill_file)
    )


def _live_allow_file_contains(candidate_ids: set[str]) -> bool:
    raw_path = settings.broker_live_allow_file.strip()
    if not raw_path or not candidate_ids:
        return False
    path = Path(raw_path)
    if not path.is_file():
        return False
    try:
        entries = {
            line.split("#", 1)[0].strip()
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
        }
    except OSError:
        return False
    entries.discard("")
    return bool(entries & candidate_ids)


def _live_account_ids(account: BrokerAccount) -> set[str]:
    ids = {account.id}
    snap = account.last_snapshot or {}
    if isinstance(snap, dict) and snap.get("account_id"):
        ids.add(str(snap["account_id"]).strip())
    return {item for item in ids if item}


def _live_account_gate(db: Session, account: BrokerAccount) -> tuple[bool, str]:
    if not settings.broker_live_execution_enabled:
        return False, "Server-level BROKER_LIVE_EXECUTION_ENABLED is off"
    if settings.broker_live_confirm_phrase != LIVE_CONFIRM_PHRASE:
        return False, f"BROKER_LIVE_CONFIRM_PHRASE must equal {LIVE_CONFIRM_PHRASE!r}"
    kill_path = settings.broker_live_kill_file.strip()
    if not kill_path:
        return False, "BROKER_LIVE_KILL_FILE must be explicitly configured for live routing (kill switch cannot be skipped)"
    kp = Path(kill_path)
    if not kp.parent.is_dir():
        return False, f"BROKER_LIVE_KILL_FILE parent directory does not exist: {kp.parent}"
    if kp.exists():
        return False, f"Live kill-switch file present: {kp.name}"
    risk = db.get(RiskPolicy, account.workspace)
    if risk and risk.strategies_paused:
        return False, "Emergency halt is active; live routing is halted"
    candidate_ids = _live_account_ids(account)
    if not _live_allow_file_contains(candidate_ids):
        return False, "BROKER_LIVE_ALLOW_FILE is missing or does not contain this account's ID"
    # Lazy import avoids circular dependency (broker -> fx_risk -> risk -> broker).
    from .fx_risk import verify_active_live_manifest

    ok_manifest, detail = verify_active_live_manifest(db, account.workspace, candidate_ids, broker=account.broker)
    if not ok_manifest:
        return False, detail
    return True, detail


def missing_credential_keys(account: BrokerAccount) -> list[str]:
    keys = list(CREDENTIAL_KEYS[account.platform])
    if account.platform == "mt5" and not account.server:
        keys.append("SERVER")
    if account.platform == "mt5" and account.environment == "live":
        keys.append("SERVER_UTC_OFFSET_SECONDS")
    return [key for key in keys if not os.getenv(f"{account.credential_secret_ref}_{key}")]


def _credentials(account: BrokerAccount) -> dict[str, str]:
    missing = missing_credential_keys(account)
    if missing:
        raise BrokerServiceError(422, "credentials_required", f"Missing server-side broker credential settings: {', '.join(missing)}. Configure {account.credential_secret_ref}_* in the broker runtime secret store")
    keys = set(CREDENTIAL_KEYS[account.platform]) | {"SERVER", "TERMINAL_PATH", "SERVER_UTC_OFFSET_SECONDS"}
    return {key: os.getenv(f"{account.credential_secret_ref}_{key}", "") for key in keys if os.getenv(f"{account.credential_secret_ref}_{key}")}


def _adapter(account: BrokerAccount, *, live_authorized: bool = False):
    return create_broker_adapter(_account_config(account, live_authorized=live_authorized), _credentials(account))


def _fresh_connection(account: BrokerAccount) -> bool:
    return bool(
        account.last_checked_at
        and _aware(account.last_checked_at) > datetime.now(timezone.utc) - timedelta(seconds=settings.broker_connection_ttl_seconds)
        and account.status in {"connected", "connected_live_read_only"}
    )


def broker_capabilities() -> dict:
    mt5_dependency = importlib.util.find_spec("MetaTrader5") is not None
    ctrader_dependency = importlib.util.find_spec("ctrader_open_api") is not None
    live_configured = server_live_routing_configured()
    return {
        "liveRoutingLocked": not live_configured,
        "liveLockReason": LIVE_LOCK_REASON,
        "liveExecutionEnabled": settings.broker_live_execution_enabled,
        "liveManifestSigningEnabled": settings.fx_live_manifest_signing_enabled,
        "liveAllowFileConfigured": bool(settings.broker_live_allow_file.strip()),
        "liveKillFileConfigured": bool(settings.broker_live_kill_file.strip()),
        "liveKillFileActive": bool(settings.broker_live_kill_file.strip() and Path(settings.broker_live_kill_file.strip()).exists()),
        "demoExecutionEnabled": settings.broker_demo_execution_enabled,
        "liveRiskEnforcementMode": "enforce",
        "demoRiskEnforcementMode": (settings.fx_risk_enforcement_mode or "shadow").strip().lower(),
        "telemetryFileConfigured": bool((settings.fx_risk_telemetry_file or "").strip()),
        "fxRiskEnforcementMode": (settings.fx_risk_enforcement_mode or "shadow").strip().lower(),
        "autonomousBrokerRouting": False,
        "submissionWorkflow": "persisted-intent → 5-gate live check (if live) → stop-loss & fx-risk evaluation → admin confirmation → single submission → reconciliation",
        "platforms": {
            "mt5": {"dependencyInstalled": mt5_dependency, "runtimeReady": platform.system() == "Windows" and mt5_dependency, "runtimeRequirement": "Official MetaTrader 5 terminal and Python package on Windows", "demoHost": "broker-terminal-account", "liveHost": "broker-terminal-account"},
            "ctrader": {"dependencyInstalled": ctrader_dependency, "runtimeReady": ctrader_dependency, "runtimeRequirement": "cTrader Open API application credentials and outbound TLS access", "demoHost": "demo.ctraderapi.com:5035", "liveHost": "live.ctraderapi.com:5035"},
        },
    }


def serialize_broker_account(account: BrokerAccount) -> dict:
    live_configured = server_live_routing_configured()
    env_enabled = (
        settings.broker_demo_execution_enabled
        if account.environment == "demo"
        else live_configured
    )
    return {
        "id": account.id, "workspace": account.workspace, "alias": account.alias, "broker": account.broker,
        "platform": account.platform, "environment": account.environment, "server": account.server,
        "credentialSecretRef": account.credential_secret_ref, "missingCredentialKeys": missing_credential_keys(account),
        "symbolMap": account.symbol_map, "maxOrderVolumeLots": account.max_order_volume_lots,
        "maxOrderNotional": account.max_order_notional, "maxDailyOrders": account.max_daily_orders,
        "routingEnabled": account.routing_enabled and env_enabled,
        "configuredRoutingFlag": account.routing_enabled, "status": account.status, "connected": _fresh_connection(account),
        "lastError": account.last_error, "lastSnapshot": account.last_snapshot, "lastCheckedAt": account.last_checked_at,
        "version": account.version, "updatedBy": account.updated_by, "updatedAt": account.updated_at,
        "liveRoutingLocked": not live_configured, "autonomousRouting": False,
    }


def serialize_broker_order(order: BrokerOrder) -> dict:
    return {
        "id": order.id, "workspace": order.workspace, "accountId": order.account_id, "accountVersion": order.account_version,
        "clientOrderId": order.client_order_id, "requestHash": order.request_hash, "symbol": order.symbol,
        "side": order.side, "volumeLots": order.volume_lots, "environment": order.environment, "status": order.status,
        "referencePrice": order.reference_price, "estimatedNotional": order.estimated_notional,
        "notionalCurrency": order.notional_currency, "riskSnapshot": order.risk_snapshot,
        "brokerOrderId": order.broker_order_id, "brokerDealId": order.broker_deal_id,
        "executionPrice": order.execution_price, "executedVolumeLots": order.executed_volume_lots,
        "resultMetadata": order.result_metadata, "submissionAttempted": order.submission_attempted,
        "externalOrderSent": order.external_order_sent, "liveOrderSent": order.live_order_sent,
        "error": order.error, "createdBy": order.created_by, "createdAt": order.created_at,
        "updatedAt": order.updated_at, "validatedAt": order.validated_at, "submittedAt": order.submitted_at, "completedAt": order.completed_at,
    }


def list_broker_accounts(db: Session, workspace: str) -> list[BrokerAccount]:
    return db.query(BrokerAccount).filter(BrokerAccount.workspace == workspace).order_by(BrokerAccount.created_at, BrokerAccount.id).all()


def list_broker_orders(db: Session, workspace: str, limit: int = 100) -> list[BrokerOrder]:
    return db.query(BrokerOrder).filter(BrokerOrder.workspace == workspace).order_by(BrokerOrder.created_at.desc(), BrokerOrder.id.desc()).limit(limit).all()


def get_broker_account(db: Session, account_id: str, workspace: str) -> BrokerAccount:
    account = db.get(BrokerAccount, account_id)
    if account is None or account.workspace != workspace:
        raise BrokerServiceError(404, "not_found", "Broker account not found")
    return account


def get_broker_order(db: Session, order_id: str, workspace: str) -> BrokerOrder:
    order = db.get(BrokerOrder, order_id)
    if order is None or order.workspace != workspace:
        raise BrokerServiceError(404, "not_found", "Broker order not found")
    return order


def create_broker_account(db: Session, payload: BrokerAccountInput, actor: str, workspace: str) -> BrokerAccount:
    if db.query(BrokerAccount).filter(BrokerAccount.workspace == workspace, BrokerAccount.alias == payload.alias).first():
        raise BrokerServiceError(409, "duplicate_alias", "A broker account with this alias already exists in the workspace")
    live_configured = server_live_routing_configured()
    account = BrokerAccount(
        id=f"broker_{uuid4().hex[:16]}", workspace=workspace, **payload.model_dump(),
        routing_enabled=False,
        status="live_locked" if payload.environment == "live" and not live_configured else "not_checked",
        created_by=actor, updated_by=actor,
    )
    db.add(account)
    append_audit(db, "broker.account_created", actor, account.id, {"alias": account.alias, "broker": account.broker, "platform": account.platform, "environment": account.environment, "routing_enabled": False, "live_routing_locked": not live_configured}, workspace=workspace)
    db.commit()
    return account


def update_broker_account(db: Session, account: BrokerAccount, payload: BrokerAccountInput, actor: str) -> BrokerAccount:
    for key, value in payload.model_dump().items():
        setattr(account, key, value)
    live_configured = server_live_routing_configured()
    account.routing_enabled = False
    account.status = "live_locked" if account.environment == "live" and not live_configured else "not_checked"
    account.last_error = None
    account.last_snapshot = None
    account.last_checked_at = None
    account.version += 1
    account.updated_by = actor
    append_audit(db, "broker.account_updated", actor, account.id, {"platform": account.platform, "environment": account.environment, "version": account.version, "routing_enabled": False}, workspace=account.workspace)
    db.commit()
    return account


def check_broker_connection(db: Session, account: BrokerAccount, actor: str) -> BrokerAccount:
    try:
        snapshot = _adapter(account).check_connection()
    except (BrokerError, BrokerServiceError) as error:
        code = error.code
        message = error.message
        account.status = "configuration_required" if code == "credentials_required" else "connection_failed"
        account.last_error = message
        account.last_checked_at = datetime.now(timezone.utc)
        account.routing_enabled = False
        append_audit(db, "broker.connection_failed", actor, account.id, {"code": code, "error": message, "environment": account.environment}, workspace=account.workspace)
        db.commit()
        if isinstance(error, BrokerServiceError):
            raise
        raise BrokerServiceError(422, code, message) from error
    account.status = "connected_live_read_only" if account.environment == "live" and not server_live_routing_configured() else "connected"
    account.last_snapshot = asdict(snapshot)
    account.last_error = None
    account.last_checked_at = datetime.now(timezone.utc)
    append_audit(
        db,
        "broker.connection_succeeded",
        actor,
        account.id,
        {
            "environment": account.environment,
            "platform": account.platform,
            "account_id": snapshot.account_id,
            "server": snapshot.server,
            "currency": snapshot.currency,
            "balance": snapshot.balance,
            "equity": (snapshot.metadata or {}).get("equity"),
            "read_only": account.status == "connected_live_read_only",
        },
        workspace=account.workspace,
    )
    db.commit()
    return account


def set_broker_routing(db: Session, account: BrokerAccount, enabled: bool, actor: str) -> BrokerAccount:
    if enabled:
        if account.environment == "live":
            ok, reason = _live_account_gate(db, account)
            if not ok:
                raise BrokerServiceError(423, "live_locked", f"{LIVE_LOCK_REASON}. Failed gate: {reason}")
            assert_live_routing_locked(account.environment, allow_live_override=True)
        else:
            if not settings.broker_demo_execution_enabled:
                raise BrokerServiceError(409, "demo_execution_disabled", "Server-level BROKER_DEMO_EXECUTION_ENABLED is off")
        if not _fresh_connection(account):
            raise BrokerServiceError(409, "fresh_connection_required", "Run a successful connection check before enabling routing")
        risk = db.get(RiskPolicy, account.workspace)
        if risk and risk.strategies_paused:
            raise BrokerServiceError(409, "emergency_halt", "Emergency halt is active; broker routing cannot be enabled")
    account.routing_enabled = enabled
    account.updated_by = actor
    append_audit(db, "broker.routing_enabled" if enabled else "broker.routing_disabled", actor, account.id, {"environment": account.environment, "live_routing_locked": not server_live_routing_configured()}, workspace=account.workspace)
    db.commit()
    return account


def _payload_request(payload: BrokerOrderValidate) -> BrokerOrderRequest:
    return BrokerOrderRequest(
        client_order_id=payload.client_order_id,
        symbol=payload.symbol,
        side=payload.side,
        volume_lots=payload.volume_lots,
        stop_loss=payload.stop_loss,
    )


def _order_request(order: BrokerOrder) -> BrokerOrderRequest:
    sl_raw = (order.risk_snapshot or {}).get("stopLoss")
    stop_loss = float(sl_raw) if sl_raw is not None else None
    return BrokerOrderRequest(
        client_order_id=order.client_order_id,
        symbol=order.symbol,
        side=order.side,
        volume_lots=order.volume_lots,
        stop_loss=stop_loss,
    )


def _request_hash(account: BrokerAccount, payload: BrokerOrderValidate) -> str:
    canonical = json.dumps({"accountId": account.id, "accountVersion": account.version, **payload.model_dump()}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _daily_attempts(db: Session, account: BrokerAccount) -> int:
    day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return db.query(BrokerOrder).filter(
        BrokerOrder.account_id == account.id,
        or_(BrokerOrder.submission_attempted.is_(True), BrokerOrder.status == "submitting"),
        BrokerOrder.created_at >= day_start,
    ).count()


def _risk_snapshot(db: Session, account: BrokerAccount, request: BrokerOrderRequest, *, live_manifest_id: str | None = None) -> dict:
    risk = db.get(RiskPolicy, account.workspace)
    snap: dict = {
        "environment": account.environment, "maxOrderVolumeLots": account.max_order_volume_lots,
        "maxOrderNotional": account.max_order_notional, "maxDailyOrders": account.max_daily_orders,
        "dailySubmissionAttempts": _daily_attempts(db, account), "emergencyHalt": bool(risk and risk.strategies_paused),
        "liveRoutingLocked": not server_live_routing_configured(), "clientOrderId": request.client_order_id,
        "stopLoss": request.stop_loss,
    }
    if live_manifest_id:
        snap["liveManifestId"] = live_manifest_id
    return snap


def _new_order(db: Session, account: BrokerAccount, payload: BrokerOrderValidate, request_hash: str, actor: str, *, live_manifest_id: str | None = None) -> BrokerOrder:
    order = BrokerOrder(
        id=f"brord_{uuid4().hex[:16]}", workspace=account.workspace, account_id=account.id,
        account_version=account.version, client_order_id=payload.client_order_id, request_hash=request_hash,
        symbol=payload.symbol, side=payload.side, volume_lots=payload.volume_lots, environment=account.environment,
        status="validating", external_order_sent=False, live_order_sent=False, created_by=actor,
        risk_snapshot=_risk_snapshot(db, account, _payload_request(payload), live_manifest_id=live_manifest_id),
    )
    db.add(order)
    append_audit(db, "broker.order_intent_created", actor, order.id, {"account_id": account.id, "client_order_id": order.client_order_id, "symbol": order.symbol, "side": order.side, "volume_lots": order.volume_lots, "stop_loss": payload.stop_loss, "environment": order.environment, "live_manifest_id": live_manifest_id}, workspace=account.workspace)
    db.commit()
    return order


def _block_order(db: Session, order: BrokerOrder, reason: str, actor: str) -> BrokerOrder:
    order.status = "blocked"
    order.error = reason
    order.risk_snapshot = {**order.risk_snapshot, "blockReason": reason}
    order.completed_at = datetime.now(timezone.utc)
    append_audit(db, "broker.order_blocked", actor, order.id, {"reason": reason, "external_order_sent": False, "live_order_sent": False}, workspace=order.workspace)
    db.commit()
    return order


def _run_fx_risk_check(
    db: Session,
    *,
    account: BrokerAccount,
    order: BrokerOrder,
    validation,
    stop_loss: float,
    actor: str,
    strategies_paused: bool,
    stage: str,
) -> dict:
    # Lazy import avoids circular dependency (broker -> fx_risk -> risk -> broker).
    from .fx_risk import evaluate_broker_order_risk

    snap = account.last_snapshot or {}
    meta = snap.get("metadata") if isinstance(snap.get("metadata"), dict) else {}
    return evaluate_broker_order_risk(
        db,
        workspace=account.workspace,
        actor=actor,
        account_id=str(snap.get("account_id") or account.id),
        candidate_ids=_live_account_ids(account),
        broker=account.broker,
        environment=account.environment,
        account_currency=str(snap.get("currency") or "USD"),
        account_balance=snap.get("balance"),
        account_equity=meta.get("equity"),
        snapshot_at=account.last_checked_at,
        order_id=order.id,
        client_order_id=order.client_order_id,
        symbol=order.symbol,
        side=order.side,
        volume_lots=order.volume_lots,
        reference_price=validation.reference_price,
        estimated_notional=validation.estimated_notional,
        bid=validation.bid,
        ask=validation.ask,
        stop_loss=stop_loss,
        daily_orders_count=_daily_attempts(db, account),
        strategies_paused=strategies_paused,
        stage=stage,
        validation_metadata=validation.metadata,
    )


def validate_broker_order(db: Session, account: BrokerAccount, payload: BrokerOrderValidate, actor: str) -> BrokerOrder:
    live_authorized = False
    live_manifest_id: str | None = None
    if account.environment == "live":
        ok, reason = _live_account_gate(db, account)
        if not ok:
            raise BrokerServiceError(423, "live_locked", f"{LIVE_LOCK_REASON}. Failed gate: {reason}")
        live_authorized = True
        live_manifest_id = reason
    request_hash = _request_hash(account, payload)
    existing = db.query(BrokerOrder).filter(BrokerOrder.workspace == account.workspace, BrokerOrder.client_order_id == payload.client_order_id).first()
    if existing:
        if existing.request_hash != request_hash or existing.account_id != account.id:
            raise BrokerServiceError(409, "idempotency_conflict", "This client order ID was already used for a different request")
        return existing
    if not _fresh_connection(account):
        raise BrokerServiceError(409, "fresh_connection_required", "A fresh successful connection check is required before order validation")
    order = _new_order(db, account, payload, request_hash, actor, live_manifest_id=live_manifest_id)
    if payload.volume_lots > account.max_order_volume_lots:
        return _block_order(db, order, f"Volume exceeds the account cap of {account.max_order_volume_lots} lots", actor)
    if _daily_attempts(db, account) >= account.max_daily_orders:
        return _block_order(db, order, "Daily broker submission-attempt limit reached", actor)
    risk = db.get(RiskPolicy, account.workspace)
    paused = bool(risk and risk.strategies_paused)
    if paused:
        return _block_order(db, order, "Emergency halt is active", actor)
    try:
        adapter = _adapter(account, live_authorized=True) if live_authorized else _adapter(account)
        validation = adapter.validate_order(_payload_request(payload))
    except BrokerError as error:
        order.status = "validation_failed"
        order.error = error.message
        order.completed_at = datetime.now(timezone.utc)
        append_audit(db, "broker.order_validation_failed", actor, order.id, {"code": error.code, "error": error.message, "external_order_sent": False}, workspace=account.workspace)
        db.commit()
        raise BrokerServiceError(422, error.code, error.message) from error
    order.reference_price = validation.reference_price
    order.estimated_notional = validation.estimated_notional
    order.notional_currency = validation.notional_currency
    order.risk_snapshot = {**order.risk_snapshot, **validation.metadata, "requestedVolumeLots": payload.volume_lots, "stopLoss": payload.stop_loss}
    if validation.reference_price is None or validation.estimated_notional is None:
        return _block_order(db, order, "No reliable indicative price/notional estimate is available", actor)
    try:
        verified_sl = require_stop_loss(payload.side, validation.reference_price, payload.stop_loss)
    except BrokerError as error:
        return _block_order(db, order, error.message, actor)
    if validation.estimated_notional > account.max_order_notional:
        return _block_order(db, order, f"Estimated notional exceeds the account cap of {account.max_order_notional} {validation.notional_currency}", actor)
    fx_verdict = _run_fx_risk_check(
        db,
        account=account,
        order=order,
        validation=validation,
        stop_loss=verified_sl,
        actor=actor,
        strategies_paused=paused,
        stage="validate",
    )
    order.risk_snapshot = {**order.risk_snapshot, "fxRiskVerdict": fx_verdict}
    if (account.environment == "live" or fx_verdict["enforcementMode"] == "enforce") and fx_verdict["wouldBlock"]:
        return _block_order(db, order, f"FX risk policy denied order ({fx_verdict['subCode']}): {fx_verdict['reason']}", actor)
    order.status = "validated"
    order.validated_at = datetime.now(timezone.utc)
    append_audit(db, "broker.order_validated", actor, order.id, {"client_order_id": order.client_order_id, "reference_price": order.reference_price, "stop_loss": verified_sl, "estimated_notional": order.estimated_notional, "notional_currency": order.notional_currency, "fx_risk_decision": fx_verdict["decision"], "environment": order.environment, "live_manifest_id": live_manifest_id, "external_order_sent": False}, workspace=account.workspace)
    db.commit()
    return order


def submit_broker_order(db: Session, order: BrokerOrder, actor: str, *, confirmation: str = "SEND DEMO ORDER") -> BrokerOrder:
    if order.status in {"accepted", "filled", "partially_filled", "rejected", "cancelled"}:
        return order
    if order.status in {"unknown", "submitting"}:
        raise BrokerServiceError(409, "reconciliation_required", "This order is submitting or has an unknown outcome; reconcile it instead of retrying")
    if order.status != "validated":
        raise BrokerServiceError(409, "validated_intent_required", "Only an unchanged validated broker intent can be submitted")
    account = get_broker_account(db, order.account_id, order.workspace)
    is_live = account.environment == "live" or order.environment == "live"
    live_authorized = False
    if is_live:
        if account.environment != order.environment:
            raise BrokerServiceError(409, "environment_mismatch", "Order environment does not match broker account environment")
        if confirmation != "SEND LIVE ORDER":
            raise BrokerServiceError(422, "live_confirmation_required", "Live order submission requires explicit confirmation 'SEND LIVE ORDER'")
        ok, reason = _live_account_gate(db, account)
        if not ok:
            raise BrokerServiceError(423, "live_locked", f"{LIVE_LOCK_REASON}. Failed gate: {reason}")
        if not account.routing_enabled:
            raise BrokerServiceError(409, "routing_disabled", "Account routing must be enabled for live submission")
        live_authorized = True
    else:
        if confirmation != "SEND DEMO ORDER":
            raise BrokerServiceError(422, "demo_confirmation_required", "Demo order submission requires confirmation 'SEND DEMO ORDER'")
        if not settings.broker_demo_execution_enabled or not account.routing_enabled:
            raise BrokerServiceError(409, "routing_disabled", "Server-level demo execution and account routing must both be enabled")
    if account.version != order.account_version:
        return _block_order(db, order, "Broker account configuration changed after validation", actor)
    if not _fresh_connection(account):
        return _block_order(db, order, "Connection check is stale; validate a new intent after reconnecting", actor)
    risk = db.get(RiskPolicy, account.workspace)
    paused = bool(risk and risk.strategies_paused)
    if paused:
        return _block_order(db, order, "Emergency halt is active", actor)
    if _daily_attempts(db, account) >= account.max_daily_orders:
        return _block_order(db, order, "Daily broker submission-attempt limit reached", actor)
    if missing_credential_keys(account):
        return _block_order(db, order, "Server-side broker credentials are no longer available", actor)
    order_req = _order_request(order)
    try:
        require_stop_loss(order.side, order.reference_price, order_req.stop_loss)
    except BrokerError as error:
        return _block_order(db, order, error.message, actor)
    claimed = db.query(BrokerOrder).filter(BrokerOrder.id == order.id, BrokerOrder.status == "validated").update(
        {"status": "submitting", "error": None}, synchronize_session=False,
    )
    db.commit()
    if claimed != 1:
        db.refresh(order)
        if order.status in {"accepted", "filled", "partially_filled", "rejected", "cancelled"}:
            return order
        raise BrokerServiceError(409, "reconciliation_required" if order.status in {"unknown", "submitting"} else "validated_intent_required", "Order state changed before submission; refresh and reconcile if necessary")
    if _daily_attempts(db, account) > account.max_daily_orders:
        return _block_order(db, order, "Daily broker submission-attempt limit reached by a concurrent order", actor)
    if is_live:
        ok, reason = _live_account_gate(db, account)
        if not ok:
            return _block_order(db, order, f"Live unlock gate closed before submission: {reason}", actor)
    append_audit(db, "broker.order_submission_checks", actor, order.id, {"client_order_id": order.client_order_id, "environment": order.environment, "external_order_sent": False}, workspace=order.workspace)
    try:
        adapter = _adapter(account, live_authorized=True) if live_authorized else _adapter(account)
        validation = adapter.validate_order(order_req)
    except (BrokerError, BrokerServiceError) as error:
        order.status = "failed"
        order.error = error.message
        order.external_order_sent = False
        order.completed_at = datetime.now(timezone.utc)
        append_audit(db, "broker.order_pre_send_failed", actor, order.id, {"code": error.code, "error": error.message, "external_order_sent": False}, workspace=order.workspace)
        db.commit()
        return order
    order.reference_price = validation.reference_price
    order.estimated_notional = validation.estimated_notional
    order.notional_currency = validation.notional_currency
    if validation.reference_price is None or validation.estimated_notional is None or validation.estimated_notional > account.max_order_notional:
        return _block_order(db, order, "Pre-send price/notional validation no longer satisfies account limits", actor)
    try:
        verified_sl = require_stop_loss(order.side, validation.reference_price, order_req.stop_loss)
    except BrokerError as error:
        return _block_order(db, order, error.message, actor)
    fx_verdict = _run_fx_risk_check(
        db,
        account=account,
        order=order,
        validation=validation,
        stop_loss=verified_sl,
        actor=actor,
        strategies_paused=paused,
        stage="pre_send",
    )
    order.risk_snapshot = {**order.risk_snapshot, "fxRiskVerdict": fx_verdict}
    if (is_live or fx_verdict["enforcementMode"] == "enforce") and fx_verdict["wouldBlock"]:
        return _block_order(db, order, f"FX risk policy denied order ({fx_verdict['subCode']}): {fx_verdict['reason']}", actor)
    order.submission_attempted = True
    order.submitted_at = datetime.now(timezone.utc)
    append_audit(db, "broker.order_submission_started", actor, order.id, {"client_order_id": order.client_order_id, "stop_loss": verified_sl, "fx_risk_decision": fx_verdict["decision"], "environment": order.environment, "live_authorized": live_authorized}, workspace=order.workspace)
    db.commit()
    try:
        adapter = _adapter(account, live_authorized=True) if live_authorized else _adapter(account)
        result = adapter.submit_market_order(order_req)
    except (BrokerError, BrokerServiceError) as error:
        outcome_unknown = getattr(error, "outcome_unknown", False)
        order.status = "unknown" if outcome_unknown else "failed"
        order.error = error.message
        order.external_order_sent = None if error.outcome_unknown else False
        order.completed_at = None if error.outcome_unknown else datetime.now(timezone.utc)
        append_audit(db, "broker.order_outcome_unknown" if error.outcome_unknown else "broker.order_submission_failed", actor, order.id, {"code": error.code, "error": error.message, "external_order_sent": order.external_order_sent, "retry_forbidden": error.outcome_unknown}, workspace=order.workspace)
        notify(db, order.workspace, "broker.order_outcome_unknown" if error.outcome_unknown else "broker.order_submission_failed", "Broker order outcome unknown" if error.outcome_unknown else "Broker submission failed", error.message, order.id, {"clientOrderId": order.client_order_id, "retryForbidden": error.outcome_unknown})
        db.commit()
        return order
    order.status = result.status
    order.external_order_sent = True
    order.live_order_sent = is_live
    order.broker_order_id = result.broker_order_id
    order.broker_deal_id = result.broker_deal_id
    order.execution_price = result.execution_price
    order.executed_volume_lots = result.executed_volume_lots
    if order.executed_volume_lots is None and result.metadata.get("brokerUnitsExecuted") and order.risk_snapshot.get("lotSize"):
        order.executed_volume_lots = result.metadata["brokerUnitsExecuted"] / order.risk_snapshot["lotSize"]
    order.result_metadata = result.metadata
    order.error = result.message if result.status in {"rejected", "unknown"} else None
    order.completed_at = datetime.now(timezone.utc) if result.status in {"filled", "rejected", "cancelled"} else None
    append_audit(db, f"broker.order_{result.status}", actor, order.id, {"client_order_id": order.client_order_id, "broker_order_id": result.broker_order_id, "status": result.status, "external_order_sent": True, "live_order_sent": is_live}, workspace=order.workspace)
    env_label = "live" if is_live else "demo"
    lock_note = "Live order routed under verified 5-gate authorization." if is_live else "Live routing remains locked unless all 5 gates are enabled."
    notify(db, order.workspace, f"broker.order_{result.status}", f"Broker {env_label} order {result.status.replace('_', ' ')}", f"{order.symbol} {order.side} {order.volume_lots} lots on {account.alias}. {lock_note}", order.id, {"clientOrderId": order.client_order_id, "brokerOrderId": result.broker_order_id, "liveOrderSent": is_live})
    db.commit()
    return order


def reconcile_broker_order(db: Session, order: BrokerOrder, actor: str) -> BrokerOrder:
    if not order.submission_attempted:
        raise BrokerServiceError(409, "not_submitted", "This intent has no broker submission to reconcile")
    account = get_broker_account(db, order.account_id, order.workspace)
    try:
        result = _adapter(account).reconcile_order(_order_request(order))
    except BrokerError as error:
        order.error = error.message
        append_audit(db, "broker.order_reconciliation_failed", actor, order.id, {"code": error.code, "error": error.message, "retry_forbidden": True}, workspace=order.workspace)
        db.commit()
        raise BrokerServiceError(422, error.code, error.message) from error
    previous_status = order.status
    if previous_status in {"filled", "rejected", "cancelled"} and result.status in {"unknown", "accepted"}:
        result = replace(result, status=previous_status, message=f"Preserved last known terminal status {previous_status}; latest lookup was {result.status}")
    elif previous_status == "partially_filled" and result.status in {"unknown", "accepted"}:
        result = replace(result, status=previous_status, message=f"Preserved partial-fill status; latest lookup was {result.status}")
    order.status = result.status
    order.broker_order_id = result.broker_order_id or order.broker_order_id
    order.broker_deal_id = result.broker_deal_id or order.broker_deal_id
    order.execution_price = result.execution_price or order.execution_price
    reconciled_volume = result.executed_volume_lots
    if reconciled_volume is None and result.metadata.get("brokerUnitsExecuted") and order.risk_snapshot.get("lotSize"):
        reconciled_volume = result.metadata["brokerUnitsExecuted"] / order.risk_snapshot["lotSize"]
    if reconciled_volume is not None:
        order.executed_volume_lots = reconciled_volume
    order.error = result.message if result.status == "unknown" else None
    order.completed_at = datetime.now(timezone.utc) if result.status in {"filled", "rejected", "cancelled"} else order.completed_at
    history = list(order.result_metadata.get("reconciliations", []))
    history.append({"at": datetime.now(timezone.utc).isoformat(), "previousStatus": previous_status, "status": result.status, "message": result.message, "metadata": result.metadata})
    order.result_metadata = {**order.result_metadata, "reconciliations": history[-10:]}
    append_audit(db, "broker.order_reconciled", actor, order.id, {"previous_status": previous_status, "status": result.status, "broker_order_id": order.broker_order_id}, workspace=order.workspace)
    db.commit()
    return order


def recover_interrupted_broker_orders(db: Session) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.broker_order_recovery_seconds)
    stale = db.query(BrokerOrder).filter(BrokerOrder.status == "submitting", BrokerOrder.updated_at <= cutoff).all()
    for order in stale:
        order.status = "unknown"
        order.external_order_sent = None
        order.error = "Application restarted during broker submission; reconcile before any further action"
        append_audit(db, "broker.order_recovery_unknown", "system:broker-recovery", order.id, {"reason": order.error, "retry_forbidden": True}, workspace=order.workspace)
        notify(db, order.workspace, "broker.order_outcome_unknown", "Broker submission needs reconciliation", order.error, order.id, {"clientOrderId": order.client_order_id, "retryForbidden": True})
    if stale:
        db.commit()
    return len(stale)


def disable_workspace_broker_routing(db: Session, workspace: str, actor: str) -> int:
    accounts = db.query(BrokerAccount).filter(BrokerAccount.workspace == workspace, BrokerAccount.routing_enabled.is_(True)).all()
    for account in accounts:
        account.routing_enabled = False
        account.updated_by = actor
        append_audit(db, "broker.routing_emergency_stopped", actor, account.id, {"note": "Routing disabled only; no broker-side cancellation or liquidation is claimed", "live_order_sent": False}, workspace=workspace)
    return len(accounts)
