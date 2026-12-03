from __future__ import annotations

import asyncio
import socket
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..audit import append_audit
from ..config import settings
from ..db import SessionLocal
from ..models import AgentOutput, ResearchJob, ResearchRun, Source
from .notifications import deliver_pending_notifications


def enqueue_run(db: Session, run: ResearchRun) -> ResearchJob:
    db.flush()  # Persist the parent run before the FK-bearing durable job.
    job = ResearchJob(id=f"job_{uuid4().hex[:16]}", run_id=run.id, status="queued")
    db.add(job)
    db.flush()
    return job


def serialize_job(job: ResearchJob) -> dict:
    return {"id": job.id, "runId": job.run_id, "status": job.status, "attempts": job.attempts, "maxAttempts": job.max_attempts, "availableAt": job.available_at, "lockedAt": job.locked_at, "lockedBy": job.locked_by, "lastError": job.last_error, "createdAt": job.created_at, "updatedAt": job.updated_at}


def _stale_cutoff() -> datetime:
    return datetime.now(timezone.utc) - timedelta(seconds=settings.job_lock_timeout_seconds)


def claim_next_job(db: Session, worker_id: str) -> str | None:
    now = datetime.now(timezone.utc)
    query = db.query(ResearchJob).filter(
        or_(
            (ResearchJob.status == "queued") & (ResearchJob.available_at <= now),
            (ResearchJob.status == "running") & (ResearchJob.locked_at < _stale_cutoff()),
        )
    ).order_by(ResearchJob.created_at)
    if db.bind and db.bind.dialect.name == "postgresql":
        query = query.with_for_update(skip_locked=True)
    job = query.first()
    if job is None:
        return None
    run = db.get(ResearchRun, job.run_id)
    if run is None or run.status == "cancelled":
        job.status = "cancelled"
        db.commit()
        return None
    if job.status == "running":
        if job.attempts >= job.max_attempts:
            job.status = "failed"
            job.last_error = "Stale lock after maximum recovery attempts"
            run.status = "failed"
            run.error = job.last_error
            run.completed_at = now
            db.commit()
            return None
        _reset_run_for_retry(db, job.run_id, "stale_worker_lock")
    job.status = "running"
    job.attempts += 1
    job.locked_at = now
    job.locked_by = worker_id
    job.last_error = None
    run.status = "queued"
    db.commit()
    return job.run_id


def finish_job(db: Session, run_id: str, status: str, error: str | None = None) -> None:
    job = db.query(ResearchJob).filter(ResearchJob.run_id == run_id).first()
    if job:
        job.status = status
        if status != "queued" or error:
            job.last_error = error
        job.locked_at = None
        job.locked_by = None
        db.commit()


def _reset_run_for_retry(db: Session, run_id: str, reason: str) -> None:
    run = db.get(ResearchRun, run_id)
    if not run:
        return
    db.query(Source).filter(Source.run_id == run_id).delete(synchronize_session=False)
    for output in db.query(AgentOutput).filter(AgentOutput.run_id == run_id).all():
        output.status = "queued"
        output.stance = ""
        output.confidence = 0
        output.summary = ""
        output.source_ids = []
        output.tool_trace = []
        output.input_tokens = 0
        output.output_tokens = 0
        output.started_at = None
        output.completed_at = None
    run.status = "queued"
    run.data_snapshot = ""
    run.report = {}
    run.cost_usd = 0
    run.error = None
    run.started_at = None
    run.completed_at = None
    append_audit(db, "research.requeued", "system:worker-recovery", run.id, {"reason": reason, "previous_outputs_discarded": True})


def recover_interrupted_jobs(db: Session) -> int:
    interrupted = db.query(ResearchRun).filter(ResearchRun.status.in_(["queued", "running"])).all()
    recovered = 0
    now = datetime.now(timezone.utc)
    for run in interrupted:
        job = db.query(ResearchJob).filter(ResearchJob.run_id == run.id).first()
        if job and job.status == "cancelled":
            run.status = "cancelled"
            continue
        locked_at = job.locked_at if job and job.locked_at and job.locked_at.tzinfo else job.locked_at.replace(tzinfo=timezone.utc) if job and job.locked_at else None
        if job and job.status == "running" and locked_at and locked_at >= _stale_cutoff():
            continue  # Another live worker owns this job; startup is not a global reset.
        if run.status == "queued" and job and job.status == "queued":
            continue
        if job and job.attempts >= job.max_attempts:
            job.status = "failed"
            job.last_error = "Interrupted after the maximum recovery attempts"
            run.status = "failed"
            run.error = job.last_error
            run.completed_at = now
            continue
        _reset_run_for_retry(db, run.id, "application_restart")
        if job is None:
            job = enqueue_run(db, run)
        job.status = "queued"
        job.available_at = now
        job.locked_at = None
        job.locked_by = None
        job.last_error = "Recovered after application interruption"
        recovered += 1
    db.commit()
    return recovered


async def worker_loop() -> None:
    worker_id = f"{socket.gethostname()}:{uuid4().hex[:8]}"
    while True:
        run_id: str | None = None
        db = SessionLocal()
        try:
            run_id = claim_next_job(db, worker_id)
        finally:
            db.close()
        if run_id:
            from .research import execute_run
            await execute_run(run_id, claimed=True)
        else:
            await deliver_pending_notifications()
            await asyncio.sleep(settings.worker_poll_seconds)


def requeue_stale_jobs(db: Session) -> int:
    stale = db.query(ResearchJob).filter(ResearchJob.status == "running", ResearchJob.locked_at < _stale_cutoff()).all()
    for job in stale:
        _reset_run_for_retry(db, job.run_id, "stale_lock_sweep")
        job.status = "queued"
        job.available_at = datetime.now(timezone.utc)
        job.locked_at = None
        job.locked_by = None
    db.commit()
    return len(stale)
