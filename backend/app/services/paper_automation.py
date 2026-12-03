from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from ..audit import append_audit
from ..config import settings
from ..db import SessionLocal
from ..models import PaperAutomationPolicy, PaperAutomationRun, PaperOrder, PaperPosition, RiskPolicy
from ..schemas import PaperAutomationPolicyUpdate, PaperOrderCreate
from .notifications import notify
from .portfolio import PAPER_AUTOMATION_ACTOR, _position, create_paper_order, decide_paper_order, ensure_demo_portfolio

logger = logging.getLogger("abutron.paper-automation")
SIGNAL_SOURCE = "illustrative-fixture-day-change"


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def get_automation_policy(db: Session, workspace: str = "alpha-lab") -> PaperAutomationPolicy:
    policy = db.get(PaperAutomationPolicy, workspace)
    if policy is None:
        policy = PaperAutomationPolicy(workspace=workspace, enabled=False, next_run_at=datetime.now(timezone.utc))
        db.add(policy)
        append_audit(db, "paper.automation_initialized", "system:bootstrap", payload={"enabled": False, "broker_connected": False}, workspace=workspace)
        db.commit()
    return policy


def serialize_automation_policy(policy: PaperAutomationPolicy) -> dict:
    now = datetime.now(timezone.utc)
    lease_active = bool(policy.lease_owner and policy.lease_expires_at and _aware(policy.lease_expires_at) > now)
    return {
        "workspace": policy.workspace,
        "enabled": policy.enabled,
        "strategy": policy.strategy,
        "symbols": policy.symbols,
        "maxOrderNotional": policy.max_order_notional,
        "maxTradesPerDay": policy.max_trades_per_day,
        "intervalSeconds": policy.interval_seconds,
        "nextRunAt": policy.next_run_at,
        "leaseActive": lease_active,
        "lastError": policy.last_error,
        "version": policy.version,
        "updatedBy": policy.updated_by,
        "updatedAt": policy.updated_at,
        "workerAvailable": settings.paper_automation_worker_enabled,
        "signalSource": SIGNAL_SOURCE,
        "executionScope": "internal-paper-simulation",
        "brokerDemoConnected": False,
        "liveTrading": False,
    }


def serialize_automation_run(run: PaperAutomationRun) -> dict:
    return {
        "id": run.id,
        "workspace": run.workspace,
        "policyVersion": run.policy_version,
        "trigger": run.trigger,
        "strategy": run.strategy,
        "status": run.status,
        "decisions": run.decisions,
        "orderIds": run.order_ids,
        "actor": run.actor,
        "error": run.error,
        "externalOrderSent": False,
        "createdAt": run.created_at,
        "completedAt": run.completed_at,
    }


def update_automation_policy(db: Session, payload: PaperAutomationPolicyUpdate, actor: str, workspace: str = "alpha-lab") -> PaperAutomationPolicy:
    policy = get_automation_policy(db, workspace)
    was_enabled = policy.enabled
    for key, value in payload.model_dump().items():
        setattr(policy, key, value)
    policy.version += 1
    policy.updated_by = actor
    policy.next_run_at = datetime.now(timezone.utc)
    policy.last_error = None
    # Any policy change revokes an in-flight cycle; a new cycle must use the
    # new limits rather than continuing with stale configuration.
    policy.lease_owner = None
    policy.lease_expires_at = None
    event_type = "paper.automation_enabled" if policy.enabled and not was_enabled else "paper.automation_disabled" if was_enabled and not policy.enabled else "paper.automation_updated"
    append_audit(db, event_type, actor, payload={**payload.model_dump(), "version": policy.version, "signal_source": SIGNAL_SOURCE, "external_order_sent": False}, workspace=workspace)
    if was_enabled != policy.enabled:
        notify(db, workspace, event_type, f"Paper automation {'enabled' if policy.enabled else 'disabled'}", f"{actor} changed the internal paper-only automation state. This path cannot send broker orders.", payload={"version": policy.version})
    db.commit()
    return policy


def stop_automation(db: Session, actor: str, workspace: str = "alpha-lab") -> PaperAutomationPolicy:
    policy = get_automation_policy(db, workspace)
    if policy.enabled or policy.lease_owner:
        policy.enabled = False
        policy.lease_owner = None
        policy.lease_expires_at = None
        policy.version += 1
        policy.updated_by = actor
        append_audit(db, "paper.automation_stopped", actor, payload={"external_order_sent": False}, workspace=workspace)
        notify(db, workspace, "paper.automation_stopped", "Paper automation stopped", f"{actor} disabled autonomous internal paper trading. Manual paper orders still require admin approval.")
        db.commit()
    return policy


def list_automation_runs(db: Session, workspace: str, limit: int = 30) -> list[PaperAutomationRun]:
    return db.query(PaperAutomationRun).filter(PaperAutomationRun.workspace == workspace).order_by(PaperAutomationRun.created_at.desc()).limit(limit).all()


def _claim_policy(db: Session, workspace: str, manual: bool) -> str | None:
    policy = get_automation_policy(db, workspace)
    if not policy.enabled:
        return None
    now = datetime.now(timezone.utc)
    if policy.lease_owner and policy.lease_expires_at and _aware(policy.lease_expires_at) > now:
        return None
    if not manual and _aware(policy.next_run_at) > now:
        return None
    owner = f"paper-automation:{uuid4().hex[:12]}"
    conditions = [
        PaperAutomationPolicy.workspace == workspace,
        PaperAutomationPolicy.enabled.is_(True),
        or_(PaperAutomationPolicy.lease_expires_at.is_(None), PaperAutomationPolicy.lease_expires_at <= now),
    ]
    if not manual:
        conditions.append(PaperAutomationPolicy.next_run_at <= now)
    claimed = db.execute(
        update(PaperAutomationPolicy).where(*conditions).values(lease_owner=owner, lease_expires_at=now + timedelta(seconds=settings.paper_automation_lease_seconds)).execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        db.rollback()
        return None
    db.commit()
    return owner


def _current_cycle_policy(db: Session, workspace: str, owner: str, version: int) -> PaperAutomationPolicy | None:
    return db.query(PaperAutomationPolicy).execution_options(populate_existing=True).filter(
        PaperAutomationPolicy.workspace == workspace,
        PaperAutomationPolicy.enabled.is_(True),
        PaperAutomationPolicy.lease_owner == owner,
        PaperAutomationPolicy.lease_expires_at > datetime.now(timezone.utc),
        PaperAutomationPolicy.version == version,
    ).first()


def _release_cycle_lease(db: Session, workspace: str, owner: str, next_run_at: datetime, error: str | None = None) -> None:
    db.execute(
        update(PaperAutomationPolicy).where(
            PaperAutomationPolicy.workspace == workspace,
            PaperAutomationPolicy.lease_owner == owner,
        ).values(lease_owner=None, lease_expires_at=None, next_run_at=next_run_at, last_error=error).execution_options(synchronize_session=False)
    )


def _signal(policy: PaperAutomationPolicy, position: PaperPosition) -> tuple[str, str]:
    change = position.day_change_pct
    if policy.strategy == "momentum":
        if change >= 0.5:
            return "buy", f"Fixture momentum: day change {change:.2f}% ≥ 0.50%"
        if change <= -0.5:
            return "sell", f"Fixture momentum: day change {change:.2f}% ≤ −0.50%"
    else:
        if change <= -0.5:
            return "buy", f"Fixture mean reversion: day change {change:.2f}% ≤ −0.50%"
        if change >= 0.5:
            return "sell", f"Fixture mean reversion: day change {change:.2f}% ≥ 0.50%"
    return "hold", f"Fixture day change {change:.2f}% is inside the no-trade band"


def _reject_interrupted_orders(db: Session, workspace: str, actor: str) -> int:
    stale = db.query(PaperOrder).filter(
        PaperOrder.workspace == workspace,
        PaperOrder.automation_run_id.is_not(None),
        PaperOrder.status == "pending_approval",
    ).all()
    for order in stale:
        order.status = "rejected"
        order.rejection_reason = "Automation cycle interrupted before the internal sandbox decision"
        order.reason = order.rejection_reason
        append_audit(db, "paper.automation_order_rejected", actor, order.id, {"reason": order.rejection_reason, "external_order_sent": False})
    if stale:
        db.commit()
    return len(stale)


def run_automation_cycle(db: Session, workspace: str = "alpha-lab", trigger: str = "manual", actor: str = "workspace-admin") -> PaperAutomationRun | None:
    owner = _claim_policy(db, workspace, manual=trigger == "manual")
    if owner is None:
        return None
    ensure_demo_portfolio(db, workspace)
    policy = db.get(PaperAutomationPolicy, workspace)
    if policy is None or policy.lease_owner != owner:
        return None
    run = PaperAutomationRun(
        id=f"auto_{uuid4().hex[:16]}", workspace=workspace, policy_version=policy.version,
        trigger=trigger, strategy=policy.strategy, status="running", decisions=[], order_ids=[], actor=actor,
        external_order_sent=False,
    )
    db.add(run)
    append_audit(db, "paper.automation_cycle_started", actor, run.id, {"trigger": trigger, "strategy": run.strategy, "signal_source": SIGNAL_SOURCE, "broker_connected": False}, workspace=workspace)
    db.commit()
    decisions: list[dict] = []
    order_ids: list[str] = []
    try:
        _reject_interrupted_orders(db, workspace, actor)
        risk = db.get(RiskPolicy, workspace)
        if risk and risk.strategies_paused:
            decisions = [{"symbol": symbol, "signal": "blocked", "status": "blocked", "reason": "Demo emergency halt is active", "externalOrderSent": False} for symbol in policy.symbols]
            run.status = "blocked"
        else:
            day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            trades_today = db.query(PaperOrder).filter(
                PaperOrder.workspace == workspace,
                PaperOrder.automation_run_id.is_not(None),
                PaperOrder.created_at >= day_start,
                PaperOrder.status.in_(["pending_approval", "executed_sandbox"]),
            ).count()
            for index, symbol in enumerate(policy.symbols):
                active_policy = _current_cycle_policy(db, workspace, owner, run.policy_version)
                if active_policy is None:
                    reason = "Automation was stopped, reconfigured, or lost its lease before this symbol was evaluated"
                    decisions.extend({"symbol": remaining, "signal": "blocked", "status": "blocked", "reason": reason, "externalOrderSent": False} for remaining in policy.symbols[index:])
                    break
                policy = active_policy
                position = _position(db, workspace, symbol)
                if position is None or position.reference_price <= 0:
                    decisions.append({"symbol": symbol, "signal": "blocked", "status": "blocked", "reason": "No fixture position/reference price", "externalOrderSent": False})
                    continue
                side, rationale = _signal(policy, position)
                if trades_today >= policy.max_trades_per_day:
                    decisions.append({"symbol": symbol, "signal": side, "status": "skipped", "reason": f"Daily automation limit reached ({policy.max_trades_per_day} trades)", "externalOrderSent": False})
                    continue
                if side == "hold" or (side == "sell" and position.quantity <= 0):
                    decisions.append({"symbol": symbol, "signal": side, "status": "held", "reason": rationale if side == "hold" else "No long fixture position is available to sell", "dayChangePct": position.day_change_pct, "externalOrderSent": False})
                    continue
                notional = policy.max_order_notional if side == "buy" else min(policy.max_order_notional, position.quantity * position.reference_price)
                quantity = round(notional / position.reference_price, 6)
                if quantity <= 0:
                    decisions.append({"symbol": symbol, "signal": side, "status": "held", "reason": "Calculated quantity is below fixture precision", "externalOrderSent": False})
                    continue
                order = create_paper_order(db, PaperOrderCreate(symbol=symbol, side=side, quantity=quantity), PAPER_AUTOMATION_ACTOR, workspace, automation_run_id=run.id)
                if order.status == "pending_approval":
                    order = decide_paper_order(db, order, "approve", "Policy-approved autonomous internal paper cycle", PAPER_AUTOMATION_ACTOR, automated=True, automation_lease_owner=owner)
                order_ids.append(order.id)
                if order.status == "executed_sandbox":
                    trades_today += 1
                decisions.append({
                    "symbol": symbol, "signal": side, "status": order.status, "reason": order.rejection_reason or rationale,
                    "orderId": order.id, "quantity": order.quantity, "referencePrice": order.reference_price,
                    "notional": round(order.quantity * order.reference_price, 2), "externalOrderSent": False,
                })
            run.status = "completed"
        now = datetime.now(timezone.utc)
        run.decisions = decisions
        run.order_ids = order_ids
        run.completed_at = now
        run.external_order_sent = False
        _release_cycle_lease(db, workspace, owner, now + timedelta(seconds=policy.interval_seconds))
        executed = sum(1 for decision in decisions if decision["status"] == "executed_sandbox")
        append_audit(db, "paper.automation_cycle_completed", actor, run.id, {"status": run.status, "decisions": decisions, "executed_sandbox": executed, "external_order_sent": False}, workspace=workspace)
        if executed:
            notify(db, workspace, "paper.automation_cycle", f"Paper automation: {executed} sandbox fill{'s' if executed != 1 else ''}", f"{run.strategy} completed with {executed} internal paper fill(s). No broker order was sent.", run.id, {"decisions": decisions})
        db.commit()
    except Exception as error:
        db.rollback()
        run = db.get(PaperAutomationRun, run.id)
        policy = db.get(PaperAutomationPolicy, workspace)
        if run:
            run.status = "failed"
            run.error = str(error)[:2000]
            run.decisions = decisions
            run.order_ids = order_ids
            run.completed_at = datetime.now(timezone.utc)
        if policy:
            _release_cycle_lease(db, workspace, owner, datetime.now(timezone.utc) + timedelta(seconds=policy.interval_seconds), str(error)[:2000])
        append_audit(db, "paper.automation_cycle_failed", actor, run.id, {"error": str(error)[:2000], "external_order_sent": False}, workspace=workspace)
        db.commit()
    return run


def recover_interrupted_automation(db: Session) -> int:
    """Finalize crashed runs without disturbing a healthy lease on another replica."""
    now = datetime.now(timezone.utc)
    active_workspaces = {
        row[0] for row in db.query(PaperAutomationPolicy.workspace).filter(
            PaperAutomationPolicy.lease_owner.is_not(None),
            PaperAutomationPolicy.lease_expires_at > now,
        ).all()
    }
    stale_runs = db.query(PaperAutomationRun).filter(PaperAutomationRun.status == "running").all()
    recovered = 0
    for run in stale_runs:
        if run.workspace in active_workspaces:
            continue
        orders = db.query(PaperOrder).filter(PaperOrder.workspace == run.workspace, PaperOrder.automation_run_id == run.id).order_by(PaperOrder.created_at, PaperOrder.id).all()
        decisions = list(run.decisions or [])
        represented = {decision.get("orderId") for decision in decisions}
        for order in orders:
            if order.status == "pending_approval":
                order.status = "rejected"
                order.rejection_reason = "Automation worker restarted before the internal sandbox decision"
                order.reason = order.rejection_reason
                append_audit(db, "paper.automation_order_rejected", "system:paper-automation-recovery", order.id, {"reason": order.rejection_reason, "external_order_sent": False}, workspace=run.workspace)
            if order.id not in represented:
                decisions.append({
                    "symbol": order.symbol, "signal": order.side, "status": order.status,
                    "reason": order.rejection_reason or order.reason, "orderId": order.id,
                    "quantity": order.quantity, "referencePrice": order.reference_price,
                    "notional": round(order.quantity * order.reference_price, 2), "externalOrderSent": False,
                })
        run.decisions = decisions
        run.order_ids = [order.id for order in orders]
        run.status = "interrupted"
        run.error = "Automation worker restarted before the cycle completed; unfinished intents were rejected"
        run.completed_at = now
        append_audit(db, "paper.automation_cycle_interrupted", "system:paper-automation-recovery", run.id, {"order_ids": run.order_ids, "external_order_sent": False}, workspace=run.workspace)
        notify(db, run.workspace, "paper.automation_interrupted", "Interrupted paper automation recovered", "The stale run was finalized and unfinished intents were rejected. Existing sandbox fills were preserved. No external order was sent.", run.id)
        recovered += 1
    if recovered:
        db.commit()
    return recovered


def run_due_automation_once() -> int:
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        workspaces = [row[0] for row in db.query(PaperAutomationPolicy.workspace).filter(PaperAutomationPolicy.enabled.is_(True), PaperAutomationPolicy.next_run_at <= now).all()]
    finally:
        db.close()
    completed = 0
    for workspace in workspaces:
        db = SessionLocal()
        try:
            run = run_automation_cycle(db, workspace, trigger="scheduled", actor=PAPER_AUTOMATION_ACTOR)
            completed += int(run is not None)
        finally:
            db.close()
    return completed


async def automation_worker_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(run_due_automation_once)
        except Exception:
            logger.exception("Paper automation worker iteration failed")
        await asyncio.sleep(settings.paper_automation_poll_seconds)
