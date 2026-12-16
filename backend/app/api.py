from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import __version__
from .audit import verify_audit_chain
from .config import settings
from .db import get_db
from .models import AuditEvent, BacktestRecord, Notification, PaperOrder, ResearchJob, ResearchRun, ReviewTask, RunComparison, User
from .schemas import (
    ApprovalCreate,
    BacktestCreate,
    BrokerAccountInput,
    BrokerOrderSubmit,
    BrokerOrderValidate,
    BrokerRoutingUpdate,
    CommentCreate,
    FxManifestIssueRequest,
    FxOrderEvaluateRequest,
    PaperAutomationPolicyUpdate,
    PaperOrderCreate,
    PaperOrderDecision,
    ResearchRunCreate,
    ResearchRunOut,
    ReviewTaskCreate,
    ReviewTaskUpdate,
    RiskPolicyUpdate,
    RunComparisonCreate,
)
from .security import CurrentUser, authorize, check_rate_limit
from .services.backtest import save_backtest
from .services.broker import (
    BrokerServiceError,
    broker_capabilities,
    check_broker_connection,
    create_broker_account,
    get_broker_account,
    get_broker_order,
    list_broker_accounts,
    list_broker_orders,
    reconcile_broker_order,
    serialize_broker_account,
    serialize_broker_order,
    server_live_routing_configured,
    set_broker_routing,
    submit_broker_order,
    update_broker_account,
    validate_broker_order,
)
from .services.brokers.base import BrokerError
from .services.collaboration import add_comment, compare_runs, create_task, list_comments, list_comparisons, list_tasks, save_comparison, update_task
from .services.exports import export_audit, investment_committee_pdf
from .services.fx_risk import (
    FxRiskServiceError,
    get_public_key_info,
    serialize_manifest_record,
)
from .services.fx_risk import evaluate_intent as evaluate_fx_order_intent
from .services.fx_risk import issue_manifest as issue_fx_manifest
from .services.fx_risk import list_manifests as list_fx_manifests
from .services.notifications import serialize_notification
from .services.paper_automation import (
    get_automation_policy,
    list_automation_runs,
    run_automation_cycle,
    serialize_automation_policy,
    serialize_automation_run,
    stop_automation,
    update_automation_policy,
)
from .services.portfolio import calculate_scenarios, create_paper_order, decide_paper_order, portfolio_snapshot, serialize_order
from .services.research import cancel_run, create_run, execute_run, get_run, list_runs, record_approval, serialize_run
from .services.risk import emergency_stop, get_risk_policy, resume_demo, serialize_policy, update_risk_policy

router = APIRouter(prefix="/api/v1")


def _run(db: Session, run_id: str, user: User) -> ResearchRun:
    run = get_run(db, run_id)
    if run is None or run.workspace != user.workspace:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Research run not found")
    return run


def _read(user: User) -> User:
    authorize(user, "viewer")
    return user


def _write(db: Session, user: User, endpoint: str = "write") -> User:
    authorize(user, "analyst")
    check_rate_limit(db, user, endpoint)
    return user


@contextmanager
def _broker_errors():
    try:
        yield
    except BrokerServiceError as error:
        raise HTTPException(error.status_code, error.message) from error
    except BrokerError as error:
        raise HTTPException(423 if error.code == "live_locked" else 422, error.message) from error


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict[str, Any]:
    db.execute(text("SELECT 1"))
    live_configured = server_live_routing_configured()
    return {"status": "ok", "version": __version__, "database": "ready", "dataProvider": settings.data_provider, "agentProvider": settings.agent_provider, "schedulerEnabled": settings.scheduler_enabled, "durableWorker": settings.worker_enabled and not settings.job_inline_execution, "paperAutomationWorker": settings.paper_automation_worker_enabled, "brokerIntegration": True, "brokerDemoExecutionEnabled": settings.broker_demo_execution_enabled, "liveTrading": live_configured, "liveRoutingLocked": not live_configured, "paperExecution": "sandbox-only"}


@router.get("/auth/session")
def session(user: CurrentUser) -> dict:
    return {"actor": user.actor, "role": "researcher" if user.role == "analyst" else user.role, "workspace": user.workspace, "authMode": settings.auth_mode, "liveTrading": server_live_routing_configured()}


@router.get("/research/runs", response_model=list[ResearchRunOut])
def research_runs(user: CurrentUser, limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)) -> list[ResearchRunOut]:
    _read(user)
    return list_runs(db, limit, user.workspace)


@router.post("/research/runs", response_model=ResearchRunOut, status_code=status.HTTP_202_ACCEPTED)
def start_research(payload: ResearchRunCreate, background: BackgroundTasks, user: CurrentUser, db: Session = Depends(get_db)) -> ResearchRunOut:
    _write(db, user, "research")
    run = create_run(db, payload, user.id, user.workspace)
    if settings.job_inline_execution:
        background.add_task(execute_run, run.id)
    return serialize_run(run)


@router.get("/research/runs/{run_id}", response_model=ResearchRunOut)
def research_run(run_id: str, user: CurrentUser, db: Session = Depends(get_db)) -> ResearchRunOut:
    _read(user)
    return serialize_run(_run(db, run_id, user))


@router.post("/research/runs/{run_id}/approval", response_model=ResearchRunOut)
def approve_research(run_id: str, payload: ApprovalCreate, user: CurrentUser, db: Session = Depends(get_db)) -> ResearchRunOut:
    authorize(user, "approver")
    check_rate_limit(db, user, "write")
    return record_approval(db, _run(db, run_id, user), payload.decision, payload.note, user.actor)


@router.post("/research/runs/{run_id}/cancel", response_model=ResearchRunOut)
def cancel_research(run_id: str, user: CurrentUser, db: Session = Depends(get_db)) -> ResearchRunOut:
    _write(db, user)
    return cancel_run(db, _run(db, run_id, user), user.actor)


@router.get("/research/runs/{run_id}/comments")
def research_comments(run_id: str, user: CurrentUser, db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    return list_comments(db, _run(db, run_id, user))


@router.post("/research/runs/{run_id}/comments", status_code=status.HTTP_201_CREATED)
def research_comment(run_id: str, payload: CommentCreate, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _write(db, user)
    return add_comment(db, _run(db, run_id, user), payload, user.actor)


@router.post("/research/runs/{run_id}/tasks", status_code=status.HTTP_201_CREATED)
def research_task(run_id: str, payload: ReviewTaskCreate, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _write(db, user)
    return create_task(db, _run(db, run_id, user), payload, user.actor)


@router.get("/research/compare")
def research_compare(left: str, right: str, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _read(user)
    return compare_runs(_run(db, left, user), _run(db, right, user))


@router.post("/research/comparisons", status_code=status.HTTP_201_CREATED)
def save_research_comparison(payload: RunComparisonCreate, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _write(db, user)
    return save_comparison(db, _run(db, payload.left_run_id, user), _run(db, payload.right_run_id, user), payload, user.actor)


@router.get("/research/comparisons")
def saved_research_comparisons(user: CurrentUser, db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    return list_comparisons(db, user.workspace)


@router.get("/research/comparisons/{comparison_id}")
def saved_research_comparison(comparison_id: str, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _read(user)
    item = db.get(RunComparison, comparison_id)
    if item is None or item.workspace != user.workspace:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Saved comparison not found")
    from .services.collaboration import serialize_comparison
    return serialize_comparison(item)


@router.get("/research/runs/{run_id}/ic-pack.pdf")
def research_pdf(run_id: str, user: CurrentUser, db: Session = Depends(get_db)) -> Response:
    _read(user)
    run = _run(db, run_id, user)
    if run.status != "succeeded":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only completed research can be exported")
    return Response(investment_committee_pdf(run), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="abutron-{run.ticker}-{run.id}-ic-pack.pdf"'})


@router.get("/review/tasks")
def review_tasks(user: CurrentUser, run_id: str | None = None, db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    return list_tasks(db, user.workspace, run_id)


@router.patch("/review/tasks/{task_id}")
def review_task(task_id: str, payload: ReviewTaskUpdate, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _write(db, user)
    task = db.get(ReviewTask, task_id)
    if task is None or task.workspace != user.workspace:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Review task not found")
    if user.role != "admin" and task.assignee not in {user.id, user.email}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the assignee or an administrator can update this task")
    return update_task(db, task, payload, user.actor)


@router.get("/notifications")
def notifications(user: CurrentUser, limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    items = db.query(Notification).filter(Notification.workspace == user.workspace, Notification.channel == "in_app").order_by(Notification.id.desc()).limit(limit).all()
    return [serialize_notification(item) for item in items]


@router.post("/notifications/{notification_id}/read")
def read_notification(notification_id: int, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _read(user)
    item = db.get(Notification, notification_id)
    if item is None or item.workspace != user.workspace or item.channel != "in_app":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    from datetime import datetime, timezone
    item.read_at = datetime.now(timezone.utc)
    db.commit()
    return serialize_notification(item)


@router.get("/jobs")
def jobs(user: CurrentUser, limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)) -> list[dict]:
    authorize(user, "admin")
    rows = db.query(ResearchJob).join(ResearchRun, ResearchRun.id == ResearchJob.run_id).filter(ResearchRun.workspace == user.workspace).order_by(ResearchJob.created_at.desc()).limit(limit).all()
    return [{"id": job.id, "runId": job.run_id, "status": job.status, "attempts": job.attempts, "maxAttempts": job.max_attempts, "availableAt": job.available_at, "lockedAt": job.locked_at, "lockedBy": job.locked_by, "lastError": job.last_error} for job in rows]


@router.post("/backtests")
def start_backtest(payload: BacktestCreate, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _write(db, user)
    record = save_backtest(db, payload, user.id, user.workspace)
    return {"id": record.id, "name": record.name, "createdAt": record.created_at, **record.result}


@router.get("/backtests")
def backtests(user: CurrentUser, limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    records = db.query(BacktestRecord).filter(BacktestRecord.workspace == user.workspace).order_by(BacktestRecord.created_at.desc()).limit(limit).all()
    return [{"id": record.id, "name": record.name, "createdAt": record.created_at, **record.result} for record in records]


@router.get("/backtests/{backtest_id}")
def backtest(backtest_id: str, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _read(user)
    record = db.get(BacktestRecord, backtest_id)
    if record is None or record.workspace != user.workspace:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Backtest not found")
    return {"id": record.id, "name": record.name, "createdAt": record.created_at, **record.result}


@router.get("/portfolio/demo")
def demo_portfolio(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _read(user)
    return portfolio_snapshot(db, user.workspace)


@router.get("/portfolio/scenarios")
def portfolio_scenarios(user: CurrentUser, multiplier: float = Query(default=1, gt=0, le=3), db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    return calculate_scenarios(db, multiplier, user.workspace)


@router.get("/paper/orders")
def paper_orders(user: CurrentUser, limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    orders = db.query(PaperOrder).filter(PaperOrder.workspace == user.workspace).order_by(PaperOrder.created_at.desc()).limit(limit).all()
    return [serialize_order(order) for order in orders]


@router.post("/paper/orders", status_code=status.HTTP_201_CREATED)
def create_order(payload: PaperOrderCreate, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _write(db, user)
    return serialize_order(create_paper_order(db, payload, user.id, user.workspace))


@router.post("/paper/orders/{order_id}/decision")
def review_order(order_id: str, payload: PaperOrderDecision, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    order = db.get(PaperOrder, order_id)
    if order is None or order.workspace != user.workspace:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper order intent not found")
    return serialize_order(decide_paper_order(db, order, payload.decision, payload.reason, user.actor))


@router.get("/paper/automation/policy")
def paper_automation_policy(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _read(user)
    return serialize_automation_policy(get_automation_policy(db, user.workspace))


@router.put("/paper/automation/policy")
def save_paper_automation_policy(payload: PaperAutomationPolicyUpdate, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    return serialize_automation_policy(update_automation_policy(db, payload, user.actor, user.workspace))


@router.post("/paper/automation/stop")
def stop_paper_automation(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    return serialize_automation_policy(stop_automation(db, user.actor, user.workspace))


@router.post("/paper/automation/run", status_code=status.HTTP_200_OK)
def run_paper_automation(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    run = run_automation_cycle(db, user.workspace, trigger="manual", actor=user.actor)
    if run is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Paper automation is disabled, not due, or already leased by another worker")
    return serialize_automation_run(run)


@router.get("/paper/automation/runs")
def paper_automation_runs(user: CurrentUser, limit: int = Query(default=30, ge=1, le=100), db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    return [serialize_automation_run(run) for run in list_automation_runs(db, user.workspace, limit)]


@router.get("/brokers/capabilities")
def broker_integration_capabilities(user: CurrentUser) -> dict:
    _read(user)
    return broker_capabilities()


@router.get("/brokers/accounts")
def broker_accounts(user: CurrentUser, db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    return [serialize_broker_account(account) for account in list_broker_accounts(db, user.workspace)]


@router.post("/brokers/accounts", status_code=status.HTTP_201_CREATED)
def create_account(payload: BrokerAccountInput, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    with _broker_errors():
        return serialize_broker_account(create_broker_account(db, payload, user.actor, user.workspace))


@router.put("/brokers/accounts/{account_id}")
def update_account(account_id: str, payload: BrokerAccountInput, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    with _broker_errors():
        account = get_broker_account(db, account_id, user.workspace)
        return serialize_broker_account(update_broker_account(db, account, payload, user.actor))


@router.post("/brokers/accounts/{account_id}/check")
def check_account_connection(account_id: str, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    with _broker_errors():
        account = get_broker_account(db, account_id, user.workspace)
        return serialize_broker_account(check_broker_connection(db, account, user.actor))


@router.post("/brokers/accounts/{account_id}/routing")
def change_account_routing(account_id: str, payload: BrokerRoutingUpdate, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    with _broker_errors():
        account = get_broker_account(db, account_id, user.workspace)
        return serialize_broker_account(set_broker_routing(db, account, payload.enabled, user.actor))


@router.get("/brokers/orders")
def broker_orders(user: CurrentUser, limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    return [serialize_broker_order(order) for order in list_broker_orders(db, user.workspace, limit)]


@router.post("/brokers/accounts/{account_id}/orders/validate", status_code=status.HTTP_201_CREATED)
def validate_order_intent(account_id: str, payload: BrokerOrderValidate, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    with _broker_errors():
        account = get_broker_account(db, account_id, user.workspace)
        return serialize_broker_order(validate_broker_order(db, account, payload, user.actor))


@router.post("/brokers/orders/{order_id}/submit")
def submit_order_intent(order_id: str, payload: BrokerOrderSubmit, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    with _broker_errors():
        order = get_broker_order(db, order_id, user.workspace)
        return serialize_broker_order(submit_broker_order(db, order, user.actor, confirmation=payload.confirmation))


@router.post("/brokers/orders/{order_id}/reconcile")
def reconcile_order_intent(order_id: str, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    with _broker_errors():
        order = get_broker_order(db, order_id, user.workspace)
        return serialize_broker_order(reconcile_broker_order(db, order, user.actor))


@router.get("/risk/policy")
def risk_policy(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _read(user)
    return serialize_policy(get_risk_policy(db, user.workspace))


@router.put("/risk/policy")
def save_risk_policy(payload: RiskPolicyUpdate, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    return serialize_policy(update_risk_policy(db, payload, user.id, user.workspace))


@router.post("/risk/emergency-stop")
def risk_emergency_stop(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    return serialize_policy(emergency_stop(db, user.id, user.workspace))


@router.post("/risk/resume")
def risk_resume(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    return serialize_policy(resume_demo(db, user.id, user.workspace))


@router.get("/risk/fx/public-key")
def fx_risk_public_key(user: CurrentUser) -> dict:
    _read(user)
    try:
        return get_public_key_info()
    except FxRiskServiceError as error:
        raise HTTPException(error.status_code, error.message) from error


@router.get("/risk/fx/manifests")
def fx_risk_manifests(
    user: CurrentUser,
    tier: str | None = Query(default=None, pattern=r"^(demo|live_standard|live_cent)$"),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[dict]:
    _read(user)
    return [serialize_manifest_record(record) for record in list_fx_manifests(db, user.workspace, tier=tier, limit=limit)]


@router.post("/risk/fx/manifests", status_code=status.HTTP_201_CREATED)
def create_fx_risk_manifest(payload: FxManifestIssueRequest, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    try:
        record, ephemeral = issue_fx_manifest(db, user.workspace, user.actor, payload)
    except FxRiskServiceError as error:
        raise HTTPException(error.status_code, error.message) from error
    return serialize_manifest_record(record, ephemeral=ephemeral)


@router.post("/risk/fx/evaluate")
def evaluate_fx_risk(payload: FxOrderEvaluateRequest, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _write(db, user)
    try:
        return evaluate_fx_order_intent(db, user.workspace, user.actor, payload)
    except FxRiskServiceError as error:
        raise HTTPException(error.status_code, error.message) from error


@router.get("/audit/events")
def audit_events(user: CurrentUser, limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)) -> list[dict]:
    _read(user)
    events = db.query(AuditEvent).filter(AuditEvent.workspace == user.workspace).order_by(AuditEvent.id.desc()).limit(limit).all()
    return [{"id": event.id, "eventType": event.event_type, "actor": event.actor, "runId": event.run_id, "payload": event.payload, "previousHash": event.previous_hash, "eventHash": event.event_hash, "createdAt": event.created_at} for event in events]


@router.get("/audit/verify")
def verify_audit(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    if not verify_audit_chain(db):
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Audit chain verification failed")
    return {"valid": True, "algorithm": "sha256-append-only-chain-v2"}


@router.post("/audit/exports", status_code=status.HTTP_201_CREATED)
def create_audit_export(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    authorize(user, "admin")
    check_rate_limit(db, user, "write")
    return export_audit(db, user.workspace, user.actor)


@router.get("/system/config")
def public_config(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _read(user)
    broker_demo_connected = any(
        account.environment == "demo" and serialize_broker_account(account)["connected"]
        for account in list_broker_accounts(db, user.workspace)
    )
    live_configured = server_live_routing_configured()
    return {"dataProvider": settings.data_provider, "agentProvider": settings.agent_provider, "model": settings.model_name, "authMode": settings.auth_mode, "scheduler": {"enabled": settings.scheduler_enabled, "timeUtc": settings.scheduler_time_utc, "tickers": settings.scheduler_tickers}, "capabilities": {"liveTrading": live_configured, "paperTrading": True, "externalOrderRoute": settings.broker_demo_execution_enabled or live_configured, "brokerIntegration": True, "brokerDemoExecutionEnabled": settings.broker_demo_execution_enabled, "liveRoutingLocked": not live_configured, "realTimeMarketData": False, "durableJobs": True, "autonomousPaperTrading": True, "paperAutomationWorker": settings.paper_automation_worker_enabled, "brokerDemoConnected": broker_demo_connected, "externalAuditConfigured": bool(settings.audit_export_s3_bucket), "notificationsConfigured": bool(settings.notification_webhook_url and settings.notification_webhook_secret)}}
