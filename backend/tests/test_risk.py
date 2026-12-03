from __future__ import annotations

import pytest


def test_persistent_policy_drives_backtest_and_order_limits(client):
    updated = client.put("/api/v1/risk/policy", json={"maxPosition": 6, "minSharpe": 1.1, "costStress": True})
    assert updated.status_code == 200
    policy = updated.json()
    assert policy["version"] == 2
    assert policy["demoOnly"] is True

    backtest = client.post("/api/v1/backtests", json={"name": "Policy test", "fee_bps": 5}).json()
    assert backtest["checks"][0]["label"] == "Out-of-sample Sharpe ≥ 1.10"
    assert len(backtest["checks"]) == 5

    # This would breach the former 5% ceiling but remains below the new 6% policy.
    order = client.post("/api/v1/paper/orders", json={"symbol": "NVDA", "side": "buy", "quantity": 200}).json()
    assert order["status"] == "pending_approval"


def test_emergency_stop_liquidates_only_sandbox_and_blocks_new_orders(client):
    stopped_response = client.post("/api/v1/risk/emergency-stop")
    assert stopped_response.status_code == 200
    assert stopped_response.json()["strategiesPaused"] is True
    book = client.get("/api/v1/portfolio/demo").json()
    assert book["gross"] == pytest.approx(0)
    assert book["net"] == pytest.approx(0)
    cash = next(position for position in book["positions"] if position["symbol"] == "CASH")
    assert cash["weight"] == pytest.approx(100)

    rejected = client.post("/api/v1/paper/orders", json={"symbol": "NVDA", "side": "buy", "quantity": 1}).json()
    assert rejected["status"] == "rejected"
    assert "halt" in rejected["reason"]
    events = client.get("/api/v1/audit/events").json()
    stop = next(event for event in events if event["eventType"] == "risk.emergency_stop")
    assert stop["payload"]["external_order_sent"] is False

    resumed = client.post("/api/v1/risk/resume").json()
    assert resumed["strategiesPaused"] is False
    # Liquidation is intentionally not undone by a resume.
    assert client.get("/api/v1/portfolio/demo").json()["gross"] == pytest.approx(0)


def test_demo_only_policy_cannot_be_disabled(client):
    response = client.put("/api/v1/risk/policy", json={"demoOnly": False})
    assert response.status_code == 422
