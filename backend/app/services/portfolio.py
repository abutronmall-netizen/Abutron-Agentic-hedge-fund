from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import update
from sqlalchemy.orm import Session

from ..audit import append_audit
from ..models import PaperAutomationPolicy, PaperAutomationRun, PaperOrder, PaperPosition, RiskPolicy
from ..schemas import PaperOrderCreate

NAV_DOLLARS = 10_420_000
PAPER_AUTOMATION_ACTOR = "system:paper-automation"
DEMO_POSITIONS = [
    ("NVDA", "NVIDIA", 4.8, 182.44, 7100 / (NAV_DOLLARS * 4.8 / 100) * 100, 1.65, "Constructive", ["equity", "ai", "risk", "single_name"]),
    ("MSFT", "Microsoft", 4.5, 512.18, 4300 / (NAV_DOLLARS * 4.5 / 100) * 100, 0.95, "Constructive", ["equity", "ai", "risk", "single_name"]),
    ("AVGO", "Broadcom", 3.2, 338.62, -1200 / (NAV_DOLLARS * 3.2 / 100) * 100, 1.3, "Review", ["equity", "ai", "risk", "single_name"]),
    ("SPY", "S&P 500 ETF", 18.0, 600.0, 18700 / (NAV_DOLLARS * 18 / 100) * 100, 1.0, "Neutral", ["equity", "risk"]),
    ("QQQ", "Nasdaq 100 ETF", 12.0, 530.0, 10200 / (NAV_DOLLARS * 12 / 100) * 100, 1.15, "Constructive", ["equity", "risk"]),
    ("XLV", "Health Care ETF", 4.8, 150.0, 1200 / (NAV_DOLLARS * 4.8 / 100) * 100, 0.55, "Neutral", ["equity", "risk"]),
    ("TLT", "20+Y Treasury ETF", -6.0, 90.0, 3400 / (NAV_DOLLARS * -6 / 100) * 100, 1.0, "Hedge", ["rates"]),
    ("GLD", "Gold Trust ETF", 4.0, 250.0, 1100 / (NAV_DOLLARS * 4 / 100) * 100, 0.2, "Hedge", ["defensive"]),
    ("CASH", "USD cash & equivalents", 54.7, 1.0, 0.0, 0.0, "Unallocated", []),
]
SCENARIOS = [
    ("equity", "Broad equity shock", "Beta-adjusted equities −10%", "equity", -0.10),
    ("ai", "AI complex repricing", "AI-linked positions −15%", "ai", -0.15),
    ("rates", "Interest-rate shock", "Long-duration bonds −8%", "rates", -0.08),
    ("liquidity", "Liquidity squeeze", "Risk assets −6%, beta adjusted", "risk", -0.06),
]


def ensure_demo_portfolio(db: Session, workspace: str = "alpha-lab") -> None:
    if db.query(PaperPosition).filter(PaperPosition.workspace == workspace).count():
        return
    for symbol, name, weight, price, change, beta, signal, tags in DEMO_POSITIONS:
        quantity = NAV_DOLLARS * weight / 100 / price
        db.add(PaperPosition(workspace=workspace, symbol=symbol, name=name, quantity=quantity, average_price=price, reference_price=price, day_change_pct=change, beta=beta, signal=signal, tags=tags))
    append_audit(db, "portfolio.seeded", "system:bootstrap", payload={"nav": NAV_DOLLARS, "simulated": True}, workspace=workspace)
    db.commit()


def _position(db: Session, workspace: str, symbol: str) -> PaperPosition | None:
    return db.query(PaperPosition).filter(PaperPosition.workspace == workspace, PaperPosition.symbol == symbol).first()


def _weights(db: Session, workspace: str = "alpha-lab") -> list[dict]:
    ensure_demo_portfolio(db, workspace)
    result = []
    display_order = {symbol: index for index, (symbol, *_rest) in enumerate(DEMO_POSITIONS)}
    stored_positions = sorted(db.query(PaperPosition).filter(PaperPosition.workspace == workspace).all(), key=lambda position: display_order.get(position.symbol, 999))
    for position in stored_positions:
        market_value = position.quantity * position.reference_price
        weight = market_value / NAV_DOLLARS * 100
        result.append({"position": position, "weight": weight, "market_value": market_value})
    return result


def calculate_scenarios(db: Session, multiplier: float = 1, workspace: str = "alpha-lab") -> list[dict]:
    if not 0 < multiplier <= 3:
        raise ValueError("Scenario multiplier must be greater than zero and no more than 3")
    weighted = _weights(db, workspace)
    scenarios = []
    for scenario_id, name, description, tag, shock in SCENARIOS:
        impact = sum(item["weight"] * item["position"].beta * shock for item in weighted if tag in item["position"].tags) * multiplier
        scenarios.append({"id": scenario_id, "name": name, "description": description, "impact": impact, "cashImpact": NAV_DOLLARS * impact / 100 / 1000, "multiplier": multiplier})
    return scenarios


def portfolio_snapshot(db: Session, workspace: str = "alpha-lab") -> dict:
    weighted = _weights(db, workspace)
    positions = []
    day_pnl = 0.0
    for item in weighted:
        position = item["position"]
        pnl = item["market_value"] * position.day_change_pct / 100
        day_pnl += pnl
        positions.append({"symbol": position.symbol, "name": position.name, "quantity": position.quantity, "averagePrice": position.average_price, "referencePrice": position.reference_price, "weight": item["weight"], "dayPnl": pnl / 1000, "beta": position.beta, "signal": position.signal, "tags": position.tags})
    gross = sum(abs(item["weight"]) for item in weighted if item["position"].symbol != "CASH")
    net = sum(item["weight"] for item in weighted if item["position"].symbol != "CASH")
    return {"nav": NAV_DOLLARS, "currency": "USD", "gross": gross, "net": net, "dayPnl": day_pnl / 1000, "positions": positions, "scenarios": calculate_scenarios(db, workspace=workspace), "data": "simulated", "orderRoute": "sandbox-only"}


def create_paper_order(db: Session, payload: PaperOrderCreate, actor: str, workspace: str = "alpha-lab", automation_run_id: str | None = None) -> PaperOrder:
    if automation_run_id is not None and actor != PAPER_AUTOMATION_ACTOR:
        raise ValueError("Automation lineage is restricted to the internal paper automation worker")
    ensure_demo_portfolio(db, workspace)
    position = _position(db, workspace, payload.symbol)
    if position is None or payload.symbol == "CASH":
        raise ValueError("No sandbox position or reference price exists for this symbol")
    signed_notional = payload.quantity * position.reference_price * (1 if payload.side == "buy" else -1)
    projected_weight = (position.quantity * position.reference_price + signed_notional) / NAV_DOLLARS * 100
    cash = _position(db, workspace, "CASH")
    insufficient_cash = payload.side == "buy" and (cash is None or signed_notional > cash.quantity * cash.reference_price)
    policy = db.get(RiskPolicy, workspace)
    max_position = policy.max_position if policy else 5
    halted = bool(policy and policy.strategies_paused)
    daily_loss = sum(item.quantity * item.reference_price * item.day_change_pct / 100 for item in db.query(PaperPosition).filter(PaperPosition.workspace == workspace).all()) / NAV_DOLLARS * 100
    daily_loss_breach = bool(policy and daily_loss <= -policy.max_daily_loss)
    rejected = halted or daily_loss_breach or ("single_name" in position.tags and abs(projected_weight) > max_position) or insufficient_cash
    rejection_reason = "Demo emergency halt is active" if halted else "Daily-loss policy has halted new order intents" if daily_loss_breach else f"Single-name exposure would exceed the {max_position:g}% policy limit" if "single_name" in position.tags and abs(projected_weight) > max_position else "Insufficient simulated cash for this purchase" if insufficient_cash else None
    order = PaperOrder(
        id=f"paper_{uuid4().hex[:16]}", workspace=workspace, symbol=payload.symbol, side=payload.side, quantity=payload.quantity,
        reference_price=position.reference_price, status="rejected" if rejected else "pending_approval",
        reason=rejection_reason or ("Autonomous fixture-signal order; internal sandbox only" if automation_run_id else "Sandbox order intent requires human approval"),
        rejection_reason=rejection_reason,
        created_by=actor, automation_run_id=automation_run_id, demo_only=True,
    )
    db.add(order)
    append_audit(db, "paper.order_requested", actor, order.id, {"symbol": order.symbol, "side": order.side, "quantity": order.quantity, "projected_weight": projected_weight, "status": order.status, "demo_only": True, "automation_run_id": automation_run_id})
    db.commit()
    return order


def decide_paper_order(db: Session, order: PaperOrder, decision: str, reason: str, actor: str, automated: bool = False, automation_lease_owner: str | None = None) -> PaperOrder:
    if order.status != "pending_approval":
        raise ValueError("Only pending order intents can be reviewed")
    if order.automation_run_id and not automated:
        raise ValueError("Automation orders cannot be approved through the human order workflow")
    if automated and (not order.automation_run_id or not automation_lease_owner or order.created_by != PAPER_AUTOMATION_ACTOR or actor != PAPER_AUTOMATION_ACTOR or decision != "approve"):
        raise ValueError("Automated approval is restricted to linked internal paper orders")
    if not order.demo_only:
        raise ValueError("Non-demo order routes are forbidden")
    if automated:
        automation_run = db.get(PaperAutomationRun, order.automation_run_id)
        # This no-op guarded UPDATE serializes with policy stop/update. If this
        # transaction wins, the fill commits before a stop; otherwise it rejects.
        lease_guard = db.execute(
            update(PaperAutomationPolicy).where(
                PaperAutomationPolicy.workspace == order.workspace,
                PaperAutomationPolicy.enabled.is_(True),
                PaperAutomationPolicy.lease_owner == automation_lease_owner,
                PaperAutomationPolicy.lease_expires_at > datetime.now(timezone.utc),
                PaperAutomationPolicy.version == (automation_run.policy_version if automation_run and automation_run.status == "running" and automation_run.workspace == order.workspace else -1),
            ).values(lease_owner=automation_lease_owner).execution_options(synchronize_session=False)
        )
        if lease_guard.rowcount != 1:
            order.status = "rejected"
            order.rejection_reason = "Paper automation was stopped, reconfigured, or lost its lease before the sandbox decision"
            order.reason = order.rejection_reason
            append_audit(db, "paper.automation_order_rejected", actor, order.id, {"reason": order.rejection_reason, "external_order_sent": False})
            db.commit()
            return order
    policy = db.get(RiskPolicy, order.workspace)
    if decision == "approve" and policy and policy.strategies_paused:
        order.status = "rejected"
        order.rejection_reason = "Demo emergency halt is active"
        order.reason = order.rejection_reason
        append_audit(db, "paper.order_rejected", actor, order.id, {"reason": order.rejection_reason, "stage": "approval"})
        db.commit()
        return order
    if decision == "reject":
        order.status = "rejected"
        order.rejection_reason = reason or "Rejected by human reviewer"
        order.approved_by = actor
        order.approved_at = datetime.now(timezone.utc)
        append_audit(db, "paper.order_rejected", actor, order.id, {"reason": order.rejection_reason})
        db.commit()
        return order
    position = _position(db, order.workspace, order.symbol)
    if position is None:
        raise ValueError("Sandbox position no longer exists")
    cash = _position(db, order.workspace, "CASH")
    notional = order.quantity * order.reference_price
    if order.side == "buy" and (cash is None or cash.quantity * cash.reference_price < notional):
        order.status = "rejected"
        order.rejection_reason = "Insufficient simulated cash at approval time"
        order.reason = order.rejection_reason
        order.approved_by = actor
        order.approved_at = datetime.now(timezone.utc)
        append_audit(db, "paper.order_rejected", actor, order.id, {"reason": order.rejection_reason, "stage": "approval"})
        db.commit()
        return order
    previous_quantity = position.quantity
    signed_quantity = order.quantity if order.side == "buy" else -order.quantity
    new_quantity = previous_quantity + signed_quantity
    if signed_quantity > 0 and previous_quantity >= 0:
        position.average_price = (previous_quantity * position.average_price + signed_quantity * order.reference_price) / new_quantity if new_quantity else 0
    position.quantity = new_quantity
    if cash is not None:
        cash.quantity -= notional if order.side == "buy" else -notional
    order.status = "executed_sandbox"
    order.reason = "Filled in the internal sandbox at the recorded reference price; no external order sent"
    order.approved_by = actor
    order.approved_at = datetime.now(timezone.utc)
    order.executed_at = datetime.now(timezone.utc)
    append_audit(db, "paper.order_approved", actor, order.id, {"demo_only": True, "automation_run_id": order.automation_run_id, "approval_type": "autonomous-paper" if automated else "human-admin"})
    append_audit(db, "paper.order_executed_sandbox", "system:paper-broker", order.id, {"previous_quantity": previous_quantity, "new_quantity": new_quantity, "reference_price": order.reference_price, "external_order_sent": False, "automation_run_id": order.automation_run_id})
    db.commit()
    return order


def serialize_order(order: PaperOrder) -> dict:
    return {"id": order.id, "symbol": order.symbol, "side": order.side, "quantity": order.quantity, "referencePrice": order.reference_price, "status": order.status, "reason": order.reason, "createdBy": order.created_by, "approvedBy": order.approved_by, "rejectionReason": order.rejection_reason, "automationRunId": order.automation_run_id, "approvalType": "autonomous-paper" if order.automation_run_id else "human-admin", "demoOnly": order.demo_only, "createdAt": order.created_at, "approvedAt": order.approved_at, "executedAt": order.executed_at}
