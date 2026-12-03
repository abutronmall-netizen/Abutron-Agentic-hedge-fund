from __future__ import annotations

import asyncio
import socket
from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal
from ..models import ResearchRun, SchedulerLock
from ..schemas import ResearchRunCreate
from .research import create_run, execute_run


def _scheduled_today(now: datetime) -> datetime:
    hour, minute = (int(part) for part in settings.scheduler_time_utc.split(":", maxsplit=1))
    return datetime.combine(now.date(), time(hour, minute), tzinfo=timezone.utc)


def _try_lock(db: Session, owner: str) -> bool:
    if db.bind and db.bind.dialect.name == "postgresql":
        return bool(db.execute(text("SELECT pg_try_advisory_lock(724198232)")).scalar())
    now = datetime.now(timezone.utc)
    lock = db.get(SchedulerLock, "daily-research")
    if lock is None:
        db.add(SchedulerLock(name="daily-research", owner=owner, expires_at=now + timedelta(seconds=90)))
        try:
            db.commit()
            return True
        except Exception:
            db.rollback()
            return False
    expires_at = lock.expires_at if lock.expires_at.tzinfo else lock.expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        lock.owner = owner
        lock.expires_at = now + timedelta(seconds=90)
        db.commit()
        return True
    return False


def _release_lock(db: Session, owner: str) -> None:
    if db.bind and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_unlock(724198232)"))
    else:
        lock = db.get(SchedulerLock, "daily-research")
        if lock and lock.owner == owner:
            db.delete(lock)
    db.commit()


async def scheduler_loop() -> None:
    owner = f"{socket.gethostname()}:{uuid4().hex[:8]}"
    while True:
        db = SessionLocal()
        locked = False
        try:
            locked = _try_lock(db, owner)
            now = datetime.now(timezone.utc)
            scheduled = _scheduled_today(now)
            if locked and now >= scheduled:
                for ticker in settings.scheduler_tickers:
                    objective = "Scheduled full company analysis"
                    existing = db.query(ResearchRun).filter(ResearchRun.workspace == settings.default_workspace, ResearchRun.ticker == ticker, ResearchRun.objective == objective, ResearchRun.created_at >= scheduled).first()
                    if existing is None:
                        run = create_run(db, ResearchRunCreate(ticker=ticker, objective=objective), "system:scheduler", settings.default_workspace)
                        if settings.job_inline_execution:
                            asyncio.create_task(execute_run(run.id))
        finally:
            if locked:
                _release_lock(db, owner)
            db.close()
        now = datetime.now(timezone.utc)
        tomorrow = _scheduled_today(now) + timedelta(days=1)
        await asyncio.sleep(min(60, max(1, (tomorrow - now).total_seconds())))
