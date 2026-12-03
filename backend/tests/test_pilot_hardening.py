from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.agents.deterministic import DeterministicAgentProvider
from app.config import settings
from app.data.fixture import FixtureDataProvider
from app.data.http import request_with_cache
from app.db import SessionLocal
from app.models import Notification, RateLimitBucket, ResearchJob, User
from app.schemas import ResearchRunCreate
from app.security import check_rate_limit
from app.services.canary import run_canary
from app.services.jobs import claim_next_job, recover_interrupted_jobs
from app.services.notifications import deliver_pending_notifications, notify
from app.services.research import cancel_run, create_run, execute_run
from app.services.scheduler import _release_lock, _try_lock


@contextmanager
def overridden(**values):
    previous = {key: getattr(settings, key) for key in values}
    try:
        for key, value in values.items():
            object.__setattr__(settings, key, value)
        yield
    finally:
        for key, value in previous.items():
            object.__setattr__(settings, key, value)


def completed_run(client, ticker="NVDA"):
    response = client.post("/api/v1/research/runs", json={"ticker": ticker})
    assert response.status_code == 202, response.text
    persisted = client.get(f"/api/v1/research/runs/{response.json()['id']}")
    assert persisted.json()["status"] == "succeeded", persisted.text
    return persisted.json()


def test_collaboration_notifications_comparison_and_pdf(client):
    left = completed_run(client)
    right = completed_run(client, "MSFT")
    comment = client.post(f"/api/v1/research/runs/{left['id']}/comments", json={"body": "Verify the revenue period before committee."})
    assert comment.status_code == 201
    assert client.get(f"/api/v1/research/runs/{left['id']}/comments").json()[0]["body"].startswith("Verify")
    task = client.post(f"/api/v1/research/runs/{left['id']}/tasks", json={"title": "Filing review", "description": "Check periods", "assignee": "analyst@example.com", "priority": "high", "due_date": "2026-12-10"})
    assert task.status_code == 201
    assert client.patch(f"/api/v1/review/tasks/{task.json()['id']}", json={"status": "in_progress"}).json()["status"] == "in_progress"
    notifications = client.get("/api/v1/notifications").json()
    assert any(item["eventType"] == "research.completed" for item in notifications)
    assert any(item["eventType"] == "review.assigned" for item in notifications)
    read = client.post(f"/api/v1/notifications/{notifications[0]['id']}/read")
    assert read.status_code == 200 and read.json()["readAt"]
    saved = client.post("/api/v1/research/comparisons", json={"name": "Issuer comparison", "left_run_id": left["id"], "right_run_id": right["id"]})
    assert saved.status_code == 201, saved.text
    assert saved.json()["result"]["tickers"] == ["NVDA", "MSFT"]
    assert client.get("/api/v1/research/comparisons").json()[0]["name"] == "Issuer comparison"
    assert client.get(f"/api/v1/research/comparisons/{saved.json()['id']}").status_code == 200
    pdf = client.get(f"/api/v1/research/runs/{left['id']}/ic-pack.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and b"%%EOF" in pdf.content[-100:]
    assert pdf.headers["content-type"] == "application/pdf"


def test_workspace_isolation_covers_research_portfolio_and_risk(client):
    run = completed_run(client)
    beta = {"X-Workspace": "beta-lab"}
    assert client.get(f"/api/v1/research/runs/{run['id']}", headers=beta).status_code == 404
    assert client.get("/api/v1/research/runs", headers=beta).json() == []
    assert client.get(f"/api/v1/research/runs/{run['id']}/comments", headers=beta).status_code == 404
    assert client.put("/api/v1/risk/policy", headers=beta, json={"maxPosition": 9}).json()["maxPosition"] == 9
    assert client.get("/api/v1/risk/policy").json()["maxPosition"] == 5
    order = client.post("/api/v1/paper/orders", headers=beta, json={"symbol": "MSFT", "side": "buy", "quantity": 1}).json()
    assert client.post(f"/api/v1/paper/orders/{order['id']}/decision", json={"decision": "approve"}).status_code == 404
    assert client.get("/api/v1/paper/orders").json() == []
    assert len(client.get("/api/v1/portfolio/demo", headers=beta).json()["positions"]) == 9


def test_viewer_and_research_approval_rbac(client):
    viewer = {"X-Demo-Role": "viewer"}
    analyst = {"X-Demo-Role": "analyst"}
    run = completed_run(client)
    assert client.get("/api/v1/research/runs", headers=viewer).status_code == 200
    assert client.post("/api/v1/research/runs", headers=viewer, json={"ticker": "NVDA"}).status_code == 403
    assert client.post(f"/api/v1/research/runs/{run['id']}/approval", headers=analyst, json={"decision": "approved"}).status_code == 403
    approver = {"X-Demo-Role": "approver"}
    assert client.post(f"/api/v1/research/runs/{run['id']}/approval", headers=approver, json={"decision": "approved"}).status_code == 200
    order = client.post("/api/v1/paper/orders", headers=approver, json={"symbol": "NVDA", "side": "buy", "quantity": 1})
    assert order.status_code == 201
    assert client.post(f"/api/v1/paper/orders/{order.json()['id']}/decision", headers=approver, json={"decision": "approve"}).status_code == 403


def test_research_rate_limit_and_workspace_budget(client):
    with overridden(research_rate_limit=1):
        assert client.post("/api/v1/research/runs", json={"ticker": "NVDA"}).status_code == 202
        limited = client.post("/api/v1/research/runs", json={"ticker": "MSFT"})
        assert limited.status_code == 429 and limited.headers["retry-after"]
    with overridden(workspace_daily_cost_budget_usd=0):
        denied = client.post("/api/v1/research/runs", json={"ticker": "NVDA"})
        assert denied.status_code == 400 and "budget" in denied.json()["detail"]


def test_rate_limiter_concurrent_increments_are_atomic(client):
    user_id = f"concurrent-{uuid4().hex}"
    db = SessionLocal()
    db.add(User(id=user_id, role="admin", workspace="alpha-lab"))
    db.commit()
    db.close()

    def increment(_index):
        session = SessionLocal()
        try:
            check_rate_limit(session, session.get(User, user_id), "read")
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(increment, range(24)))
    db = SessionLocal()
    bucket = db.query(RateLimitBucket).filter(RateLimitBucket.endpoint == "read").one()
    assert bucket.count == 24
    db.close()


def test_oidc_signature_claims_workspace_and_role_mapping(client, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class FakeJWKClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def get_signing_key_from_jwt(self, _token):
            return SimpleNamespace(key=key.public_key())

    monkeypatch.setattr(jwt, "PyJWKClient", FakeJWKClient)
    now = datetime.now(timezone.utc)

    def token(role_groups, subject="analyst-subject", expires=3600):
        return jwt.encode({"sub": subject, "iss": "https://issuer.example", "aud": "abutron", "iat": now, "exp": now + timedelta(seconds=expires), "workspace": "beta-lab", "groups": role_groups, "email": "analyst@example.com"}, key, algorithm="RS256")

    with overridden(auth_mode="oidc", oidc_issuer="https://issuer.example", oidc_audience="abutron", oidc_jwks_url="https://issuer.example/jwks", oidc_workspace_allowlist=("beta-lab",)):
        assert client.get("/api/v1/research/runs").status_code == 401
        analyst = {"Authorization": f"Bearer {token(['abutron-researchers'])}"}
        created = client.post("/api/v1/research/runs", headers=analyst, json={"ticker": "NVDA"})
        assert created.status_code == 202, created.text
        assert created.json()["workspace"] == "beta-lab"
        assert client.post(f"/api/v1/research/runs/{created.json()['id']}/approval", headers=analyst, json={"decision": "approved"}).status_code == 403
        # Highest recognized role wins even if a less privileged group is first.
        admin = {"Authorization": f"Bearer {token(['abutron-viewers', 'abutron-admins'], 'admin-subject')}"}
        assert client.post(f"/api/v1/research/runs/{created.json()['id']}/approval", headers=admin, json={"decision": "approved"}).status_code == 200
        session = client.get("/api/v1/auth/session", headers=admin).json()
        assert session["actor"] == "admin-subject" and session["role"] == "admin"
        expired = {"Authorization": f"Bearer {token(['abutron-admins'], expires=-60)}"}
        assert client.get("/api/v1/research/runs", headers=expired).status_code == 401


@pytest.mark.asyncio
async def test_signed_webhook_retry_and_persistent_delivery(client):
    db = SessionLocal()
    calls = []
    with overridden(notification_webhook_url="https://hooks.example.test/abutron", notification_webhook_secret="test-secret"):
        notify(db, "alpha-lab", "test.event", "Test", "Persistent body", payload={"safe": True})
        db.commit()
        item = db.query(Notification).filter(Notification.channel == "webhook").one()

        def handler(request):
            calls.append(request)
            return httpx.Response(503 if len(calls) == 1 else 200)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            assert await deliver_pending_notifications(http) == 0
            db.refresh(item)
            assert item.status == "pending" and item.attempts == 1
            item.available_at = datetime.now(timezone.utc)
            db.commit()
            assert await deliver_pending_notifications(http) == 1
            db.refresh(item)
            assert item.status == "delivered" and item.attempts == 2
        expected = hmac.new(b"test-secret", calls[-1].content, hashlib.sha256).hexdigest()
        assert calls[-1].headers["X-Abutron-Signature-256"] == f"sha256={expected}"
        assert json.loads(calls[-1].content)["event_type"] == "test.event"
    db.close()


def test_external_audit_export_uses_verified_signed_content(client, monkeypatch):
    import boto3
    captured = {}

    class FakeS3:
        def put_object(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(boto3, "client", lambda *_args, **_kwargs: FakeS3())
    with overridden(audit_export_s3_bucket="compliance-bucket"):
        response = client.post("/api/v1/audit/exports")
    assert response.status_code == 201, response.text
    assert response.json()["location"].startswith("s3://compliance-bucket/")
    body = captured["Body"]
    assert hashlib.sha256(body).hexdigest() == response.json()["sha256"] == captured["Metadata"]["sha256"]
    assert json.loads(body)["workspace"] == "alpha-lab"
    assert captured["ContentType"] == "application/json"


def test_audit_export_refuses_to_claim_local_only_external_delivery(client):
    with overridden(audit_export_s3_bucket=""):
        response = client.post("/api/v1/audit/exports")
    assert response.status_code == 400 and "Configure" in response.json()["detail"]


@pytest.mark.asyncio
async def test_provider_retry_then_persistent_fresh_cache(client):
    url = f"https://data.sec.gov/test-{uuid4().hex}.json"
    calls = 0

    def handler(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(503) if calls == 1 else httpx.Response(200, json={"ok": True})

    with overridden(provider_max_attempts=2, provider_cache_ttl_seconds=900):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            first = await request_with_cache(http, url, {})
            assert first.headers["X-Abutron-Cache"] == "miss" and calls == 2
            second = await request_with_cache(http, url, {})
            assert second.headers["X-Abutron-Cache"] == "hit" and calls == 2
            assert second.json() == {"ok": True}


def test_competing_workers_stale_claim_and_cancellation(client):
    db = SessionLocal()
    run = create_run(db, ResearchRunCreate(ticker="NVDA"), "worker-test")
    assert claim_next_job(db, "worker-one") == run.id
    assert claim_next_job(db, "worker-two") is None
    assert recover_interrupted_jobs(db) == 0  # Healthy worker-one must not be reset.
    job = db.query(ResearchJob).filter(ResearchJob.run_id == run.id).one()
    job.locked_at = datetime.now(timezone.utc) - timedelta(seconds=settings.job_lock_timeout_seconds + 1)
    db.commit()
    assert claim_next_job(db, "worker-two") == run.id
    assert job.attempts == 2 and job.locked_by == "worker-two"
    cancel_run(db, run, "worker-test")
    assert job.status == "cancelled"
    db.close()


@pytest.mark.asyncio
async def test_worker_shutdown_requeues_instead_of_losing_run(client):
    from app.services import research as research_service

    started = asyncio.Event()

    class SlowData:
        async def get_bundle(self, *_args, **_kwargs):
            started.set()
            await asyncio.sleep(60)

    db = SessionLocal()
    run = create_run(db, ResearchRunCreate(ticker="NVDA"), "shutdown-test")
    original = research_service.data_provider
    research_service.data_provider = lambda: SlowData()
    try:
        task = asyncio.create_task(execute_run(run.id))
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        db.expire_all()
        current = db.get(type(run), run.id)
        job = db.query(ResearchJob).filter(ResearchJob.run_id == run.id).one()
        assert current.status == "queued" and job.status == "queued"
        assert "shutdown" in job.last_error
    finally:
        research_service.data_provider = original
        db.close()


def test_scheduler_lock_is_mutually_exclusive(client):
    first, second = SessionLocal(), SessionLocal()
    owner = f"test-{uuid4().hex}"
    assert _try_lock(first, owner)
    assert not _try_lock(second, "competitor")
    _release_lock(first, owner)
    assert _try_lock(second, "competitor")
    _release_lock(second, "competitor")
    first.close()
    second.close()


@pytest.mark.asyncio
async def test_canary_reports_simulated_scope_and_provider_failure(client):
    report = await run_canary(FixtureDataProvider(), DeterministicAgentProvider(), ["NVDA", "MSFT"], simulated=True, max_cost_usd=0)
    assert report["passed"] and report["mode"] == "simulated"
    assert len(report["issuers"]) == 2 and all(len(item["agents"]) == 6 for item in report["issuers"])

    class FailedData:
        name = "mock-failure"
        async def get_bundle(self, _ticker):
            raise TimeoutError("mock provider timeout")

    failed = await run_canary(FailedData(), DeterministicAgentProvider(), ["TEST"], simulated=True)
    assert not failed["passed"] and failed["issuers"][0]["providerFailures"][0]["stage"] == "data_bundle"
