from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import __version__
from .audit import verify_audit_chain
from .config import settings
from .db import get_db
from .models import AuditEvent, BacktestRecord, PaperOrder
from .schemas import ApprovalCreate, BacktestCreate, PaperOrderCreate, PaperOrderDecision, ResearchRunCreate, ResearchRunOut, RiskPolicyUpdate
from .security import Identity, current_identity, require_admin, require_researcher
from .services.backtest import save_backtest
from .services.portfolio import calculate_scenarios, create_paper_order, decide_paper_order, portfolio_snapshot, serialize_order
from .services.research import cancel_run, create_run, execute_run, get_run, list_runs, record_approval, serialize_run
from .services.risk import emergency_stop, get_risk_policy, resume_demo, serialize_policy, update_risk_policy

router = APIRouter(prefix="/api/v1")


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict[str, Any]:
    db.execute(text("SELECT 1"))
    return {"status": "ok", "version": __version__, "database": "ready", "dataProvider": settings.data_provider, "agentProvider": settings.agent_provider, "schedulerEnabled": settings.scheduler_enabled, "liveTrading": False, "paperExecution": "sandbox-only"}


@router.get("/auth/session")
def session(identity: Identity = Depends(current_identity)) -> dict:
    return {"actor": identity.actor, "role": identity.role, "workspace": "Alpha Lab", "liveTrading": False}


@router.get("/research/runs", response_model=list[ResearchRunOut])
def research_runs(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db), _identity: Identity = Depends(require_researcher)) -> list[ResearchRunOut]:
    return list_runs(db, limit)


@router.post("/research/runs", response_model=ResearchRunOut, status_code=status.HTTP_202_ACCEPTED)
def start_research(payload: ResearchRunCreate, background: BackgroundTasks, db: Session = Depends(get_db), identity: Identity = Depends(require_researcher)) -> ResearchRunOut:
    run = create_run(db, payload, identity.actor)
    background.add_task(execute_run, run.id)
    return serialize_run(run)


@router.get("/research/runs/{run_id}", response_model=ResearchRunOut)
def research_run(run_id: str, db: Session = Depends(get_db), _identity: Identity = Depends(require_researcher)) -> ResearchRunOut:
    run = get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")
    return serialize_run(run)


@router.post("/research/runs/{run_id}/approval", response_model=ResearchRunOut)
def approve_research(run_id: str, payload: ApprovalCreate, db: Session = Depends(get_db), identity: Identity = Depends(require_researcher)) -> ResearchRunOut:
    run = get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")
    return record_approval(db, run, payload.decision, payload.note, identity.actor)


@router.post("/research/runs/{run_id}/cancel", response_model=ResearchRunOut)
def cancel_research(run_id: str, db: Session = Depends(get_db), identity: Identity = Depends(require_researcher)) -> ResearchRunOut:
    run = get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")
    return cancel_run(db, run, identity.actor)


@router.post("/backtests")
def start_backtest(payload: BacktestCreate, db: Session = Depends(get_db), identity: Identity = Depends(require_researcher)) -> dict:
    record = save_backtest(db, payload, identity.actor)
    return {"id": record.id, "name": record.name, "createdAt": record.created_at, **record.result}


@router.get("/backtests")
def backtests(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db), _identity: Identity = Depends(require_researcher)) -> list[dict]:
    records = db.query(BacktestRecord).order_by(BacktestRecord.created_at.desc()).limit(limit).all()
    return [{"id": record.id, "name": record.name, "createdAt": record.created_at, **record.result} for record in records]


@router.get("/backtests/{backtest_id}")
def backtest(backtest_id: str, db: Session = Depends(get_db), _identity: Identity = Depends(require_researcher)) -> dict:
    record = db.get(BacktestRecord, backtest_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Backtest not found")
    return {"id": record.id, "name": record.name, "createdAt": record.created_at, **record.result}


@router.get("/portfolio/demo")
def demo_portfolio(db: Session = Depends(get_db), _identity: Identity = Depends(require_researcher)) -> dict:
    return portfolio_snapshot(db)


@router.get("/portfolio/scenarios")
def portfolio_scenarios(multiplier: float = Query(default=1, gt=0, le=3), db: Session = Depends(get_db), _identity: Identity = Depends(require_researcher)) -> list[dict]:
    return calculate_scenarios(db, multiplier)


@router.get("/paper/orders")
def paper_orders(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db), _identity: Identity = Depends(require_researcher)) -> list[dict]:
    orders = db.query(PaperOrder).order_by(PaperOrder.created_at.desc()).limit(limit).all()
    return [serialize_order(order) for order in orders]


@router.post("/paper/orders", status_code=status.HTTP_201_CREATED)
def create_order(payload: PaperOrderCreate, db: Session = Depends(get_db), identity: Identity = Depends(require_researcher)) -> dict:
    order = create_paper_order(db, payload, identity.actor)
    return serialize_order(order)


@router.post("/paper/orders/{order_id}/decision")
def review_order(order_id: str, payload: PaperOrderDecision, db: Session = Depends(get_db), identity: Identity = Depends(require_admin)) -> dict:
    order = db.get(PaperOrder, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Paper order intent not found")
    return serialize_order(decide_paper_order(db, order, payload.decision, payload.reason, identity.actor))


@router.get("/risk/policy")
def risk_policy(db: Session = Depends(get_db), _identity: Identity = Depends(require_researcher)) -> dict:
    return serialize_policy(get_risk_policy(db))


@router.put("/risk/policy")
def save_risk_policy(payload: RiskPolicyUpdate, db: Session = Depends(get_db), identity: Identity = Depends(require_admin)) -> dict:
    return serialize_policy(update_risk_policy(db, payload, identity.actor))


@router.post("/risk/emergency-stop")
def risk_emergency_stop(db: Session = Depends(get_db), identity: Identity = Depends(require_admin)) -> dict:
    return serialize_policy(emergency_stop(db, identity.actor))


@router.post("/risk/resume")
def risk_resume(db: Session = Depends(get_db), identity: Identity = Depends(require_admin)) -> dict:
    return serialize_policy(resume_demo(db, identity.actor))


@router.get("/audit/events")
def audit_events(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db), _identity: Identity = Depends(require_researcher)) -> list[dict]:
    events = db.query(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit).all()
    return [{"id": event.id, "eventType": event.event_type, "actor": event.actor, "runId": event.run_id, "payload": event.payload, "previousHash": event.previous_hash, "eventHash": event.event_hash, "createdAt": event.created_at} for event in events]


@router.get("/audit/verify")
def verify_audit(db: Session = Depends(get_db), _identity: Identity = Depends(require_admin)) -> dict:
    valid = verify_audit_chain(db)
    if not valid:
        raise HTTPException(status_code=500, detail="Audit chain verification failed")
    return {"valid": True, "algorithm": "sha256-append-only-chain"}


@router.get("/system/config")
def public_config(_identity: Identity = Depends(require_researcher)) -> dict:
    return {"dataProvider": settings.data_provider, "agentProvider": settings.agent_provider, "model": settings.model_name, "scheduler": {"enabled": settings.scheduler_enabled, "timeUtc": settings.scheduler_time_utc, "tickers": settings.scheduler_tickers}, "capabilities": {"liveTrading": False, "paperTrading": True, "externalOrderRoute": False, "realTimeMarketData": settings.data_provider == "public"}}
