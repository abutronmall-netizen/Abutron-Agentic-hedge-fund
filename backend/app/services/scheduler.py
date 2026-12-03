from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta, timezone

from ..config import settings
from ..db import SessionLocal
from ..models import ResearchRun
from ..schemas import ResearchRunCreate
from .research import create_run, execute_run


def _scheduled_today(now: datetime) -> datetime:
    hour, minute = (int(part) for part in settings.scheduler_time_utc.split(":", maxsplit=1))
    return datetime.combine(now.date(), time(hour, minute), tzinfo=timezone.utc)


async def scheduler_loop() -> None:
    while True:
        db = SessionLocal()
        try:
            now = datetime.now(timezone.utc)
            scheduled = _scheduled_today(now)
            if now >= scheduled:
                start_of_day = scheduled - timedelta(hours=2)
                for ticker in settings.scheduler_tickers:
                    objective = "Scheduled full company analysis"
                    existing = db.query(ResearchRun).filter(ResearchRun.ticker == ticker, ResearchRun.objective == objective, ResearchRun.created_at >= start_of_day).first()
                    if existing is None:
                        run = create_run(db, ResearchRunCreate(ticker=ticker, objective=objective), "system:scheduler")
                        asyncio.create_task(execute_run(run.id))
        finally:
            db.close()
        now = datetime.now(timezone.utc)
        tomorrow = _scheduled_today(now) + timedelta(days=1)
        await asyncio.sleep(min(60, max(1, (tomorrow - now).total_seconds())))
