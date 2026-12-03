from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

from . import __version__
from .api import router
from .config import settings
from .db import SessionLocal, init_db
from .services.broker import recover_interrupted_broker_orders
from .services.jobs import recover_interrupted_jobs, worker_loop
from .services.paper_automation import automation_worker_loop, recover_interrupted_automation
from .services.portfolio import ensure_demo_portfolio
from .services.risk import get_risk_policy
from .services.scheduler import scheduler_loop

REQUESTS = Counter("abutron_http_requests_total", "HTTP requests", ["method", "path", "status"])
LATENCY = Histogram("abutron_http_request_seconds", "HTTP request latency", ["method", "path"])


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "level": record.levelname, "logger": record.name, "message": record.getMessage(), **getattr(record, "fields", {})}, default=str)


handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
logging.basicConfig(level=settings.log_level, handlers=[handler], force=True)
logger = logging.getLogger("abutron")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.environment == "production":
        if settings.auth_mode == "oidc":
            if not settings.oidc_issuer or not settings.oidc_jwks_url:
                raise RuntimeError("Production OIDC requires OIDC_ISSUER and OIDC_JWKS_URL")
        elif not settings.researcher_api_key or not settings.admin_api_key or settings.researcher_api_key == settings.admin_api_key:
            raise RuntimeError("Production API-key mode requires distinct ABUTRON_RESEARCHER_KEY and ABUTRON_ADMIN_KEY values")
    if settings.notification_webhook_url and not settings.notification_webhook_secret:
        raise RuntimeError("NOTIFICATION_WEBHOOK_SECRET is required when NOTIFICATION_WEBHOOK_URL is configured")
    if settings.data_provider == "public" and "example.invalid" in settings.public_data_user_agent:
        raise RuntimeError("Public data requires an identifiable PUBLIC_DATA_USER_AGENT")
    init_db()
    db = SessionLocal()
    try:
        ensure_demo_portfolio(db)
        get_risk_policy(db)
        recover_interrupted_jobs(db)
        recover_interrupted_automation(db)
        recover_interrupted_broker_orders(db)
    finally:
        db.close()
    scheduler_task = asyncio.create_task(scheduler_loop()) if settings.scheduler_enabled else None
    worker_task = asyncio.create_task(worker_loop()) if settings.worker_enabled and not settings.job_inline_execution else None
    automation_task = asyncio.create_task(automation_worker_loop()) if settings.paper_automation_worker_enabled else None
    logger.info("Abutron backend started", extra={"fields": {"version": __version__, "data_provider": settings.data_provider, "agent_provider": settings.agent_provider, "live_trading": False}})
    yield
    for task in (scheduler_task, worker_task, automation_task):
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Abutron Research API", version=__version__, description="Research, internal paper automation, and guarded MT5/cTrader broker-demo integration. Real-money routing is hard-locked.", lifespan=lifespan)


@app.middleware("http")
async def observability(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID", uuid4().hex[:16])
    started = time.perf_counter()
    if int(request.headers.get("content-length", 0) or 0) > 1_000_000:
        return JSONResponse(status_code=413, content={"detail": "Request body exceeds 1 MB"})
    response = await call_next(request)
    elapsed = time.perf_counter() - started
    route = request.scope.get("route")
    path = getattr(route, "path", request.url.path)
    REQUESTS.labels(request.method, path, str(response.status_code)).inc()
    LATENCY.labels(request.method, path).observe(elapsed)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    logger.info("HTTP request", extra={"fields": {"request_id": request_id, "method": request.method, "path": path, "status": response.status_code, "duration_ms": round(elapsed * 1000, 2)}})
    return response


@app.exception_handler(ValueError)
async def value_error_handler(_request: Request, error: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(error)})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request: Request, error: RequestValidationError):
    details = [{"type": item.get("type"), "loc": item.get("loc"), "message": item.get("msg"), "input": item.get("input")} for item in error.errors()]
    return JSONResponse(status_code=422, content={"detail": "Request validation failed", "errors": details})


@app.get("/api")
def api_root() -> dict:
    return {"name": "Abutron Research API", "version": __version__, "documentation": "/docs", "health": "/api/v1/health", "liveTrading": False}


@app.get("/metrics")
def metrics() -> PlainTextResponse:
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)


app.include_router(router)

if settings.frontend_dist.exists():
    app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="frontend")
