from __future__ import annotations

from sqlalchemy.orm import Session

from ..audit import append_audit
from ..models import PaperPosition, RiskPolicy
from ..schemas import RiskPolicyUpdate
from .portfolio import NAV_DOLLARS


def get_risk_policy(db: Session) -> RiskPolicy:
    policy = db.get(RiskPolicy, "default")
    if policy is None:
        policy = RiskPolicy(id="default")
        db.add(policy)
        append_audit(db, "risk.policy_initialized", "system:bootstrap", payload={"demo_only": True})
    return policy


def serialize_policy(policy: RiskPolicy) -> dict:
    return {
        "maxDrawdown": policy.max_drawdown, "maxPosition": policy.max_position, "maxDailyLoss": policy.max_daily_loss,
        "minSharpe": policy.min_sharpe, "requireOos": policy.require_oos, "costStress": policy.cost_stress,
        "demoOnly": policy.demo_only, "strategiesPaused": policy.strategies_paused, "version": policy.version,
        "updatedBy": policy.updated_by, "updatedAt": policy.updated_at,
    }


def update_risk_policy(db: Session, payload: RiskPolicyUpdate, actor: str) -> RiskPolicy:
    policy = get_risk_policy(db)
    for key, value in payload.model_dump().items():
        setattr(policy, key, value)
    policy.demo_only = True
    policy.version += 1
    policy.updated_by = actor
    append_audit(db, "risk.policy_updated", actor, payload={**payload.model_dump(), "version": policy.version, "demo_only": True})
    db.commit()
    return policy


def emergency_stop(db: Session, actor: str) -> RiskPolicy:
    policy = get_risk_policy(db)
    liquidated = []
    if not policy.strategies_paused:
        for position in db.query(PaperPosition).filter(PaperPosition.symbol != "CASH").all():
            if position.quantity:
                liquidated.append({"symbol": position.symbol, "quantity": position.quantity, "reference_price": position.reference_price})
                position.quantity = 0
        cash = db.get(PaperPosition, "CASH")
        if cash:
            cash.quantity = NAV_DOLLARS
            cash.average_price = 1
        policy.strategies_paused = True
        policy.version += 1
        policy.updated_by = actor
        append_audit(db, "risk.emergency_stop", actor, payload={"liquidated": liquidated, "paper_only": True, "external_order_sent": False})
        db.commit()
    return policy


def resume_demo(db: Session, actor: str) -> RiskPolicy:
    policy = get_risk_policy(db)
    if policy.strategies_paused:
        policy.strategies_paused = False
        policy.version += 1
        policy.updated_by = actor
        append_audit(db, "risk.demo_resumed", actor, payload={"note": "New order intents re-enabled; liquidated positions are not restored"})
        db.commit()
    return policy
