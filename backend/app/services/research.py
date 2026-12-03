from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..agents.base import ResearchAgentProvider
from ..agents.deterministic import DeterministicAgentProvider
from ..agents.openai_compatible import OpenAICompatibleProvider
from ..agents.validation import validate_summary
from ..audit import append_audit
from ..config import settings
from ..data.base import ResearchDataProvider
from ..data.fixture import AGENT_VIEWS, FixtureDataProvider
from ..data.public import PublicDataProvider
from ..data.quality import validate_bundle
from ..db import SessionLocal
from ..models import AgentOutput, Approval, ResearchJob, ResearchRun, Source
from ..schemas import AgentOutputOut, ResearchRunCreate, ResearchRunOut, SourceOut
from .notifications import notify


def data_provider() -> ResearchDataProvider:
    return PublicDataProvider() if settings.data_provider == "public" else FixtureDataProvider()


def agent_provider() -> ResearchAgentProvider:
    return OpenAICompatibleProvider() if settings.agent_provider == "openai" else DeterministicAgentProvider()


def _run_query(db: Session, run_id: str) -> ResearchRun | None:
    return db.execute(
        select(ResearchRun).options(selectinload(ResearchRun.sources), selectinload(ResearchRun.agent_outputs), selectinload(ResearchRun.approvals)).where(ResearchRun.id == run_id)
    ).scalar_one_or_none()


def serialize_run(run: ResearchRun) -> ResearchRunOut:
    for source in run.sources:
        if hashlib.sha256(source.excerpt.encode()).hexdigest() != source.content_hash:
            raise ValueError(f"Source integrity check failed for {source.title}; run cannot be presented as verified")
    latest_approval = max(run.approvals, key=lambda item: item.created_at, default=None)
    return ResearchRunOut(
        id=run.id, ticker=run.ticker, objective=run.objective, workspace=run.workspace, created_by=run.created_by, as_of=run.as_of, status=run.status, provider=run.provider, model=run.model,
        data_snapshot=run.data_snapshot, report=run.report, cost_usd=run.cost_usd, error=run.error, created_at=run.created_at, started_at=run.started_at,
        completed_at=run.completed_at, sources=[SourceOut.model_validate(source) for source in sorted(run.sources, key=lambda item: item.source_key)],
        agents=[AgentOutputOut.model_validate(agent) for agent in sorted(run.agent_outputs, key=lambda item: item.id)], approval=latest_approval.decision if latest_approval else None,
    )


def _workspace_daily_cost(db: Session, workspace: str) -> float:
    now = datetime.now(timezone.utc)
    day_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    return float(db.query(func.coalesce(func.sum(ResearchRun.cost_usd), 0)).filter(ResearchRun.workspace == workspace, ResearchRun.created_at >= day_start).scalar() or 0)


def create_run(db: Session, payload: ResearchRunCreate, actor: str, workspace: str = "alpha-lab") -> ResearchRun:
    active_count = db.query(ResearchRun).filter(ResearchRun.workspace == workspace, ResearchRun.status.in_(["queued", "running"])).count()
    if active_count >= settings.max_active_runs:
        raise ValueError(f"Active research limit reached ({settings.max_active_runs}); wait for a run to finish or cancel one")
    if _workspace_daily_cost(db, workspace) >= settings.workspace_daily_cost_budget_usd:
        raise ValueError("Workspace daily model-cost budget is exhausted")
    provider = agent_provider()
    run = ResearchRun(id=f"run_{uuid4().hex[:16]}", ticker=payload.ticker, objective=payload.objective.strip() or "Full company analysis", workspace=workspace, created_by=actor, as_of=payload.as_of, provider=provider.name, model=provider.model_name, status="queued", report={})
    db.add(run)
    for view in AGENT_VIEWS:
        db.add(AgentOutput(run=run, role=view["role"], display_name=view["display_name"], status="queued", model=provider.model_name))
    from .jobs import enqueue_run
    enqueue_run(db, run)
    append_audit(db, "research.requested", actor, run.id, {"ticker": run.ticker, "objective": run.objective, "as_of": run.as_of, "workspace": workspace, "data_provider": settings.data_provider})
    db.commit()
    return _run_query(db, run.id) or run


async def execute_run(run_id: str, claimed: bool = False) -> None:
    deadline = time.monotonic() + settings.run_timeout_seconds
    db = SessionLocal()
    try:
        run = _run_query(db, run_id)
        if run is None:
            return
        job = db.query(ResearchJob).filter(ResearchJob.run_id == run_id).first()
        if run.status == "cancelled" or (job and job.status == "cancelled"):
            if job:
                job.status = "cancelled"
                db.commit()
            return
        if job and not claimed:
            job.status = "running"
            job.attempts += 1
            job.locked_at = datetime.now(timezone.utc)
            job.locked_by = "inline"
        run.status = "running"
        run.started_at = datetime.now(timezone.utc)
        append_audit(db, "research.started", "system:orchestrator", run.id)
        db.commit()
        bundle = await asyncio.wait_for(data_provider().get_bundle(run.ticker, as_of=run.as_of), timeout=min(120, max(1, deadline - time.monotonic())))
        validate_bundle(bundle)
        run.data_snapshot = bundle.snapshot_id
        run.report = {**bundle.report, "point_in_time": bundle.point_in_time, "provider_metadata": bundle.provider_metadata}
        for source in bundle.sources:
            db.add(Source(run=run, **source))
        append_audit(db, "research.snapshot_sealed", "system:data-provider", run.id, {"snapshot": bundle.snapshot_id, "source_count": len(bundle.sources), "simulated": bundle.provider_metadata.get("simulated", True)})
        db.commit()
        provider = agent_provider()
        for output in sorted(run.agent_outputs, key=lambda item: item.id):
            db.refresh(run)
            if run.status == "cancelled":
                append_audit(db, "research.cancelled", "system:orchestrator", run.id)
                db.commit()
                return
            output.status = "running"
            output.started_at = datetime.now(timezone.utc)
            if job:
                job.locked_at = datetime.now(timezone.utc)
            db.commit()
            try:
                if provider.name == "openai" and run.cost_usd + settings.model_cost_budget_usd > settings.run_cost_budget_usd:
                    raise ValueError("Run model-cost budget would be exceeded by another specialist call")
                if provider.name == "openai" and _workspace_daily_cost(db, run.workspace) + settings.model_cost_budget_usd > settings.workspace_daily_cost_budget_usd:
                    raise ValueError("Workspace daily model-cost budget would be exceeded")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Overall research-run timeout exceeded")
                result = await asyncio.wait_for(provider.analyze(output.role, output.display_name, bundle), timeout=min(settings.model_timeout_seconds + 5, remaining))
                validate_summary(result.summary, result.source_ids, {source["source_key"] for source in bundle.sources}, {"report": bundle.report, "sources": bundle.sources})
                actual_cost = result.input_tokens / 1_000_000 * settings.model_input_cost_per_million + result.output_tokens / 1_000_000 * settings.model_output_cost_per_million
                run.cost_usd += actual_cost
                if run.cost_usd > settings.run_cost_budget_usd:
                    raise ValueError("Run model-cost budget was exceeded")
                output.status = "complete"
                output.stance = result.stance
                output.confidence = result.confidence
                output.summary = result.summary
                output.source_ids = result.source_ids
                output.tool_trace = result.tool_trace
                output.model = result.model
                output.input_tokens = result.input_tokens
                output.output_tokens = result.output_tokens
                output.completed_at = datetime.now(timezone.utc)
                append_audit(db, "agent.completed", f"agent:{output.role}", run.id, {"confidence": result.confidence, "source_ids": result.source_ids, "model": result.model, "cost_usd": actual_cost, "run_cost_usd": run.cost_usd})
                db.commit()
            except Exception as error:
                output.status = "failed"
                output.summary = str(error)
                output.completed_at = datetime.now(timezone.utc)
                run.status = "failed"
                run.error = f"{output.role}: {error}"
                run.completed_at = datetime.now(timezone.utc)
                append_audit(db, "agent.failed", f"agent:{output.role}", run.id, {"error": str(error)})
                notify(db, run.workspace, "research.failed", f"{run.ticker} research failed", run.error or "A specialist failed", run.id)
                db.commit()
                return
            if settings.agent_step_delay_seconds:
                await asyncio.sleep(settings.agent_step_delay_seconds)
        run.status = "succeeded"
        run.completed_at = datetime.now(timezone.utc)
        append_audit(db, "research.completed", "system:orchestrator", run.id, {"agent_count": len(run.agent_outputs), "cost_usd": run.cost_usd})
        notify(db, run.workspace, "research.completed", f"{run.ticker} committee complete", f"{len(run.agent_outputs)} specialist views are ready for review.", run.id, {"cost_usd": run.cost_usd})
        db.commit()
    except Exception as error:
        run = _run_query(db, run_id)
        if run:
            run.status = "failed"
            run.error = str(error)
            run.completed_at = datetime.now(timezone.utc)
            append_audit(db, "research.failed", "system:orchestrator", run.id, {"error": str(error)})
            notify(db, run.workspace, "research.failed", f"{run.ticker} research failed", run.error or "Research failed", run.id)
            db.commit()
    except asyncio.CancelledError:
        db.rollback()
        current = db.get(ResearchRun, run_id)
        if current and current.status not in {"succeeded", "cancelled"}:
            from .jobs import _reset_run_for_retry
            _reset_run_for_retry(db, run_id, "worker_shutdown")
            job = db.query(ResearchJob).filter(ResearchJob.run_id == run_id).first()
            if job:
                job.status = "queued"
                job.locked_at = None
                job.locked_by = None
                job.last_error = "Requeued during worker shutdown"
            db.commit()
        raise
    finally:
        current = db.get(ResearchRun, run_id)
        if current:
            from .jobs import finish_job
            status = current.status if current.status in {"succeeded", "cancelled", "queued"} else "failed"
            finish_job(db, run_id, status, current.error)
        db.close()


def recover_interrupted_runs(db: Session) -> int:
    interrupted = db.query(ResearchRun).filter(ResearchRun.status.in_(["queued", "running"])).all()
    for run in interrupted:
        run.status = "failed"
        run.error = "Research was interrupted by an application restart. Start a new run; no agent result was assumed."
        run.completed_at = datetime.now(timezone.utc)
        for output in run.agent_outputs:
            if output.status in {"queued", "running"}:
                output.status = "failed"
                output.summary = "Interrupted before this specialist produced a verified result."
        append_audit(db, "research.interrupted", "system:recovery", run.id, {"reason": "application_restart"})
    if interrupted:
        db.commit()
    return len(interrupted)


def list_runs(db: Session, limit: int = 50, workspace: str | None = None) -> list[ResearchRunOut]:
    statement = select(ResearchRun).options(selectinload(ResearchRun.sources), selectinload(ResearchRun.agent_outputs), selectinload(ResearchRun.approvals))
    if workspace:
        statement = statement.where(ResearchRun.workspace == workspace)
    runs = db.execute(statement.order_by(ResearchRun.created_at.desc()).limit(limit)).scalars().unique().all()
    return [serialize_run(run) for run in runs]


def get_run(db: Session, run_id: str) -> ResearchRun | None:
    return _run_query(db, run_id)


def record_approval(db: Session, run: ResearchRun, decision: str, note: str, actor: str) -> ResearchRunOut:
    if run.status != "succeeded":
        raise ValueError("Only a completed research run can be reviewed")
    approval = Approval(run=run, decision=decision, note=note, actor=actor)
    db.add(approval)
    append_audit(db, "research.reviewed", actor, run.id, {"decision": decision, "note": note, "portfolio_action": False})
    notify(db, run.workspace, "research.reviewed", f"{run.ticker} brief {decision}", f"{actor} recorded a {decision} decision.", run.id)
    db.commit()
    return serialize_run(run)


def cancel_run(db: Session, run: ResearchRun, actor: str) -> ResearchRunOut:
    if run.status not in {"queued", "running"}:
        raise ValueError("Only queued or running research can be cancelled")
    run.status = "cancelled"
    run.completed_at = datetime.now(timezone.utc)
    job = db.query(ResearchJob).filter(ResearchJob.run_id == run.id).first()
    if job:
        job.status = "cancelled"
        job.locked_at = None
        job.locked_by = None
    append_audit(db, "research.cancel_requested", actor, run.id)
    db.commit()
    return serialize_run(run)
