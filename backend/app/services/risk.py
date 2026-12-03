from __future__ import annotations

from sqlalchemy.orm import Session

from ..audit import append_audit
from ..models import PaperAutomationPolicy, PaperPosition, RiskPolicy
from ..schemas import RiskPolicyUpdate
from .broker import disable_workspace_broker_routing
from .portfolio import NAV_DOLLARS, _position


def get_risk_policy(db: Session, workspace: str = "alpha-lab") -> RiskPolicy:
    policy = db.get(RiskPolicy, workspace)
    if policy is None:
        policy = RiskPolicy(id=workspace)
        db.add(policy)
        append_audit(db, "risk.policy_initialized", "system:bootstrap", payload={"demo_only": True}, workspace=workspace)
    return policy


def serialize_policy(policy: RiskPolicy) -> dict:
    return {
        "maxDrawdown": policy.max_drawdown, "maxPosition": policy.max_position, "maxDailyLoss": policy.max_daily_loss,
        "minSharpe": policy.min_sharpe, "requireOos": policy.require_oos, "costStress": policy.cost_stress,
        "demoOnly": policy.demo_only, "strategiesPaused": policy.strategies_paused, "version": policy.version,
        "updatedBy": policy.updated_by, "updatedAt": policy.updated_at,
    }


def update_risk_policy(db: Session, payload: RiskPolicyUpdate, actor: str, workspace: str = "alpha-lab") -> RiskPolicy:
    policy = get_risk_policy(db, workspace)
    for key, value in payload.model_dump().items():
        setattr(policy, key, value)
    policy.demo_only = True
    policy.require_oos = True
    policy.version += 1
    policy.updated_by = actor
    append_audit(db, "risk.policy_updated", actor, payload={**payload.model_dump(), "version": policy.version, "demo_only": True}, workspace=workspace)
    db.commit()
    return policy


def emergency_stop(db: Session, actor: str, workspace: str = "alpha-lab") -> RiskPolicy:
    policy = get_risk_policy(db, workspace)
    was_paused = policy.strategies_paused
    if not was_paused:
        # Persist the halt first so concurrent broker/paper submissions fail closed.
        policy.strategies_paused = True
        policy.version += 1
        policy.updated_by = actor
        db.commit()
    automation = db.get(PaperAutomationPolicy, workspace)
    if automation and automation.enabled:
        automation.enabled = False
        automation.lease_owner = None
        automation.lease_expires_at = None
        automation.updated_by = actor
        append_audit(db, "paper.automation_emergency_stopped", actor, payload={"external_order_sent": False}, workspace=workspace)
        db.commit()
    disabled_broker_accounts = disable_workspace_broker_routing(db, workspace, actor)
    if disabled_broker_accounts:
        db.commit()
    liquidated = []
    if not was_paused:
        for position in db.query(PaperPosition).filter(PaperPosition.workspace == workspace, PaperPosition.symbol != "CASH").all():
            if position.quantity:
                liquidated.append({"symbol": position.symbol, "quantity": position.quantity, "reference_price": position.reference_price})
                position.quantity = 0
        cash = _position(db, workspace, "CASH")
        if cash:
            cash.quantity = NAV_DOLLARS
            cash.average_price = 1
        append_audit(db, "risk.emergency_stop", actor, payload={"liquidated": liquidated, "paper_only": True, "external_order_sent": False}, workspace=workspace)
        db.commit()
    return policy


def resume_demo(db: Session, actor: str, workspace: str = "alpha-lab") -> RiskPolicy:
    policy = get_risk_policy(db, workspace)
    if policy.strategies_paused:
        policy.strategies_paused = False
        policy.version += 1
        policy.updated_by = actor
        append_audit(db, "risk.demo_resumed", actor, payload={"note": "New order intents re-enabled; liquidated positions are not restored"}, workspace=workspace)
        db.commit()
    return policy
