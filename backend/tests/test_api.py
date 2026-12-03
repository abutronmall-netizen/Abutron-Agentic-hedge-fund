from __future__ import annotations

import pytest


def test_health_and_session(client):
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["liveTrading"] is False
    assert health.json()["paperExecution"] == "sandbox-only"
    session = client.get("/api/v1/auth/session")
    assert session.status_code == 200
    assert session.json()["role"] == "admin"


def test_research_run_persists_sources_agents_and_approval(client):
    response = client.post("/api/v1/research/runs", json={"ticker": "nvda", "objective": "Test full analysis"})
    assert response.status_code == 202
    run_id = response.json()["id"]
    completed = client.get(f"/api/v1/research/runs/{run_id}")
    assert completed.status_code == 200
    body = completed.json()
    assert body["status"] == "succeeded"
    assert body["ticker"] == "NVDA"
    assert body["data_snapshot"].startswith("fixture_")
    assert len(body["sources"]) == 4
    assert len(body["agents"]) == 6
    assert all(agent["status"] == "complete" for agent in body["agents"])
    assert all(source["content_hash"] for source in body["sources"])
    approved = client.post(f"/api/v1/research/runs/{run_id}/approval", json={"decision": "approved", "note": "Sources reviewed"})
    assert approved.status_code == 200
    assert approved.json()["approval"] == "approved"
    assert client.get("/api/v1/audit/verify").json()["valid"] is True


def test_research_run_validation_and_missing_fixture(client):
    invalid = client.post("/api/v1/research/runs", json={"ticker": "bad ticker!"})
    assert invalid.status_code == 422
    response = client.post("/api/v1/research/runs", json={"ticker": "UNKNOWN"})
    run_id = response.json()["id"]
    failed = client.get(f"/api/v1/research/runs/{run_id}").json()
    assert failed["status"] == "failed"
    assert "No fixture research bundle" in failed["error"]


def test_cancel_queued_research(client):
    from app.db import SessionLocal
    from app.schemas import ResearchRunCreate
    from app.services.research import create_run

    db = SessionLocal()
    run = create_run(db, ResearchRunCreate(ticker="MSFT"), "test")
    run_id = run.id
    db.close()
    cancelled = client.post(f"/api/v1/research/runs/{run_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert client.post(f"/api/v1/research/runs/{run_id}/approval", json={"decision": "approved"}).status_code == 400


def test_backtest_api_and_determinism(client):
    payload = {"name": "API validation", "family": "Momentum", "lookback": 20, "threshold": 1, "fee_bps": 5, "seed": 42}
    first = client.post("/api/v1/backtests", json=payload)
    assert first.status_code == 200
    result = first.json()
    assert result["methodology"]["signal_lag_sessions"] == 1
    assert len(result["checks"]) == 5
    assert result["checks"][-1]["label"] == "Positive unseen return at 2× turnover cost"
    second = client.post("/api/v1/backtests", json=payload).json()
    assert result["test"] == second["test"]
    assert client.get("/api/v1/backtests").status_code == 200


def test_portfolio_scenarios_scale_and_export_shape(client):
    base_response = client.get("/api/v1/portfolio/scenarios?multiplier=1")
    doubled_response = client.get("/api/v1/portfolio/scenarios?multiplier=2")
    assert base_response.status_code == 200
    base = base_response.json()
    doubled = doubled_response.json()
    for first, second in zip(base, doubled, strict=True):
        assert second["impact"] == first["impact"] * 2
    book = client.get("/api/v1/portfolio/demo").json()
    assert book["orderRoute"] == "sandbox-only"
    assert len(book["positions"]) == 9
    assert book["gross"] > 0
    assert book["dayPnl"] == pytest.approx(44.8)
    assert [position["symbol"] for position in book["positions"]] == ["NVDA", "MSFT", "AVGO", "SPY", "QQQ", "XLV", "TLT", "GLD", "CASH"]


def test_paper_order_requires_approval_and_stays_sandboxed(client):
    created = client.post("/api/v1/paper/orders", json={"symbol": "NVDA", "side": "buy", "quantity": 1})
    assert created.status_code == 201
    order = created.json()
    assert order["status"] == "pending_approval"
    assert order["demoOnly"] is True
    executed = client.post(f"/api/v1/paper/orders/{order['id']}/decision", json={"decision": "approve", "reason": "Sandbox test approved"})
    assert executed.status_code == 200
    assert executed.json()["status"] == "executed_sandbox"
    events = client.get("/api/v1/audit/events").json()
    execution = next(event for event in events if event["eventType"] == "paper.order_executed_sandbox")
    assert execution["payload"]["external_order_sent"] is False
    book = client.get("/api/v1/portfolio/demo").json()
    cash = next(position for position in book["positions"] if position["symbol"] == "CASH")
    assert cash["weight"] < 54.7


def test_paper_order_policy_rejection(client):
    created = client.post("/api/v1/paper/orders", json={"symbol": "NVDA", "side": "buy", "quantity": 10000})
    assert created.status_code == 201
    assert created.json()["status"] == "rejected"
    assert "5%" in created.json()["reason"]


def test_http_rbac_separates_researcher_and_admin(client):
    from app.config import settings

    object.__setattr__(settings, "researcher_api_key", "research-key")
    object.__setattr__(settings, "admin_api_key", "admin-key")
    try:
        assert client.get("/api/v1/research/runs").status_code == 401
        researcher = {"X-API-Key": "research-key"}
        admin = {"X-API-Key": "admin-key"}
        assert client.get("/api/v1/research/runs", headers=researcher).status_code == 200
        order = client.post("/api/v1/paper/orders", headers=researcher, json={"symbol": "MSFT", "side": "buy", "quantity": 1}).json()
        assert client.post(f"/api/v1/paper/orders/{order['id']}/decision", headers=researcher, json={"decision": "approve"}).status_code == 403
        approved = client.post(f"/api/v1/paper/orders/{order['id']}/decision", headers=admin, json={"decision": "approve", "reason": "RBAC test"})
        assert approved.status_code == 200
        assert approved.json()["approvedBy"] == "workspace-admin"
        assert client.put("/api/v1/risk/policy", headers=researcher, json={}).status_code == 403
        assert client.get("/api/v1/audit/verify", headers=researcher).status_code == 403
        assert client.get("/api/v1/audit/verify", headers=admin).status_code == 200
    finally:
        object.__setattr__(settings, "researcher_api_key", "")
        object.__setattr__(settings, "admin_api_key", "")


def test_metrics_and_security_headers(client):
    response = client.get("/api/v1/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert "abutron_http_requests_total" in metrics.text
