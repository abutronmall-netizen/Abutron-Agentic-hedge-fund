from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.db import SessionLocal
from app.models import PaperAutomationPolicy, PaperAutomationRun, PaperOrder
from app.services.paper_automation import recover_interrupted_automation, run_due_automation_once
from app.services.portfolio import PAPER_AUTOMATION_ACTOR


def policy_payload(**overrides):
    payload = {
        "enabled": True,
        "strategy": "momentum",
        "symbols": ["NVDA", "MSFT", "AVGO"],
        "maxOrderNotional": 250,
        "maxTradesPerDay": 2,
        "intervalSeconds": 300,
    }
    payload.update(overrides)
    return payload


def test_automation_defaults_disabled_and_is_admin_only(client):
    policy = client.get("/api/v1/paper/automation/policy")
    assert policy.status_code == 200
    assert policy.json()["enabled"] is False
    assert policy.json()["brokerDemoConnected"] is False and policy.json()["liveTrading"] is False
    assert client.post("/api/v1/paper/automation/run").status_code == 409
    for role in ("viewer", "analyst", "approver"):
        headers = {"X-Demo-Role": role}
        assert client.put("/api/v1/paper/automation/policy", headers=headers, json=policy_payload()).status_code == 403
        assert client.post("/api/v1/paper/automation/run", headers=headers).status_code == 403
        assert client.post("/api/v1/paper/automation/stop", headers=headers).status_code == 403
    assert "/api/v1/live/orders" not in client.get("/openapi.json").json()["paths"]


def test_autonomous_cycle_is_capped_audited_and_sandbox_only(client):
    enabled = client.put("/api/v1/paper/automation/policy", json=policy_payload())
    assert enabled.status_code == 200 and enabled.json()["enabled"] is True
    response = client.post("/api/v1/paper/automation/run")
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["status"] == "completed" and run["externalOrderSent"] is False
    assert len(run["orderIds"]) == 2
    assert [item["status"] for item in run["decisions"][:2]] == ["executed_sandbox", "executed_sandbox"]
    assert run["decisions"][2]["status"] == "skipped" and "Daily automation limit" in run["decisions"][2]["reason"]
    orders = [order for order in client.get("/api/v1/paper/orders").json() if order["automationRunId"] == run["id"]]
    assert len(orders) == 2
    assert all(order["status"] == "executed_sandbox" and order["demoOnly"] for order in orders)
    assert all(order["approvedBy"] == PAPER_AUTOMATION_ACTOR and order["approvalType"] == "autonomous-paper" for order in orders)
    assert all(order["quantity"] * order["referencePrice"] <= 250.01 for order in orders)
    second = client.post("/api/v1/paper/automation/run").json()
    assert second["orderIds"] == [] and all(item["status"] == "skipped" for item in second["decisions"])
    assert client.get("/api/v1/audit/verify").json()["valid"] is True
    event_types = [event["eventType"] for event in client.get("/api/v1/audit/events").json()]
    assert "paper.automation_cycle_completed" in event_types and "paper.order_executed_sandbox" in event_types


def test_emergency_stop_disables_automation_and_resume_does_not_restart_it(client):
    client.put("/api/v1/paper/automation/policy", json=policy_payload())
    assert client.post("/api/v1/risk/emergency-stop").status_code == 200
    policy = client.get("/api/v1/paper/automation/policy").json()
    assert policy["enabled"] is False and policy["leaseActive"] is False
    assert client.post("/api/v1/paper/automation/run").status_code == 409
    client.post("/api/v1/risk/resume")
    assert client.get("/api/v1/paper/automation/policy").json()["enabled"] is False
    assert client.get("/api/v1/paper/automation/runs").json() == []


def test_automation_lease_and_workspace_isolation(client):
    beta = {"X-Workspace": "beta-lab"}
    client.put("/api/v1/paper/automation/policy", json=policy_payload())
    client.put("/api/v1/paper/automation/policy", headers=beta, json=policy_payload(symbols=["AVGO"], strategy="mean_reversion"))
    db = SessionLocal()
    policy = db.get(PaperAutomationPolicy, "alpha-lab")
    policy.lease_owner = "another-worker"
    policy.lease_expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    db.commit()
    db.close()
    assert client.post("/api/v1/paper/automation/run").status_code == 409
    beta_run = client.post("/api/v1/paper/automation/run", headers=beta)
    assert beta_run.status_code == 200
    assert len(client.get("/api/v1/paper/automation/runs", headers=beta).json()) == 1
    assert client.get("/api/v1/paper/automation/runs").json() == []
    db = SessionLocal()
    policy = db.get(PaperAutomationPolicy, "alpha-lab")
    policy.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    db.close()
    assert client.post("/api/v1/paper/automation/run").status_code == 200
    assert len(client.get("/api/v1/paper/automation/runs").json()) == 1
    assert all(order["symbol"] == "AVGO" for order in client.get("/api/v1/paper/orders", headers=beta).json())


def test_interrupted_automation_order_cannot_be_human_approved(client):
    client.put("/api/v1/paper/automation/policy", json=policy_payload(symbols=["AVGO"], strategy="mean_reversion"))
    db = SessionLocal()
    interrupted_run = PaperAutomationRun(id="auto_interrupted", workspace="alpha-lab", policy_version=1, trigger="scheduled", strategy="momentum", status="running", decisions=[], order_ids=[], actor=PAPER_AUTOMATION_ACTOR, external_order_sent=False)
    order = PaperOrder(id="paper_interrupted_auto", workspace="alpha-lab", symbol="NVDA", side="buy", quantity=1, reference_price=182.44, status="pending_approval", reason="Interrupted", created_by=PAPER_AUTOMATION_ACTOR, automation_run_id=interrupted_run.id, demo_only=True)
    db.add(interrupted_run)
    db.add(order)
    db.commit()
    db.close()
    denied = client.post("/api/v1/paper/orders/paper_interrupted_auto/decision", json={"decision": "approve"})
    assert denied.status_code == 400 and "Automation orders" in denied.json()["detail"]
    response = client.post("/api/v1/paper/automation/run")
    assert response.status_code == 200
    stale = next(order for order in client.get("/api/v1/paper/orders").json() if order["id"] == "paper_interrupted_auto")
    assert stale["status"] == "rejected" and "interrupted" in stale["reason"]


def test_stop_between_symbols_blocks_remaining_automation_fills(client):
    client.put("/api/v1/paper/automation/policy", json=policy_payload())
    from app.services import paper_automation
    original = paper_automation._signal
    calls = 0

    def stop_after_first_signal(policy, position):
        nonlocal calls
        calls += 1
        if calls == 2:
            stop = client.post("/api/v1/paper/automation/stop")
            assert stop.status_code == 200
        return original(policy, position)

    paper_automation._signal = stop_after_first_signal
    try:
        response = client.post("/api/v1/paper/automation/run")
    finally:
        paper_automation._signal = original
    assert response.status_code == 200
    run = response.json()
    assert len(run["orderIds"]) == 2
    assert [decision["status"] for decision in run["decisions"]] == ["executed_sandbox", "rejected", "blocked"]
    assert "stopped" in run["decisions"][1]["reason"]
    orders = client.get("/api/v1/paper/orders").json()
    automated = sorted((order for order in orders if order["automationRunId"] == run["id"]), key=lambda order: order["createdAt"])
    assert [order["status"] for order in automated] == ["executed_sandbox", "rejected"]
    assert client.get("/api/v1/audit/verify").json()["valid"] is True


def test_scheduled_worker_runs_only_due_enabled_policies(client):
    client.put("/api/v1/paper/automation/policy", json=policy_payload(symbols=["AVGO"], strategy="mean_reversion"))
    db = SessionLocal()
    policy = db.get(PaperAutomationPolicy, "alpha-lab")
    policy.next_run_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    db.commit()
    db.close()
    assert run_due_automation_once() == 0
    db = SessionLocal()
    policy = db.get(PaperAutomationPolicy, "alpha-lab")
    policy.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    db.close()
    assert run_due_automation_once() == 1
    run = client.get("/api/v1/paper/automation/runs").json()[0]
    assert run["trigger"] == "scheduled" and run["actor"] == PAPER_AUTOMATION_ACTOR
    assert run_due_automation_once() == 0


def test_startup_recovery_reconciles_stale_runs_and_preserves_healthy_leases(client):
    client.put("/api/v1/paper/automation/policy", json=policy_payload())
    db = SessionLocal()
    stale_run = PaperAutomationRun(id="auto_crashed", workspace="alpha-lab", policy_version=2, trigger="scheduled", strategy="momentum", status="running", decisions=[], order_ids=[], actor=PAPER_AUTOMATION_ACTOR, external_order_sent=False)
    pending = PaperOrder(id="paper_crashed_pending", workspace="alpha-lab", symbol="NVDA", side="sell", quantity=1, reference_price=182.44, status="pending_approval", reason="Interrupted", created_by=PAPER_AUTOMATION_ACTOR, automation_run_id=stale_run.id, demo_only=True)
    filled = PaperOrder(id="paper_crashed_filled", workspace="alpha-lab", symbol="MSFT", side="sell", quantity=1, reference_price=512.18, status="executed_sandbox", reason="Already filled in sandbox", created_by=PAPER_AUTOMATION_ACTOR, automation_run_id=stale_run.id, demo_only=True)
    db.add_all([stale_run, pending, filled])
    db.commit()
    assert recover_interrupted_automation(db) == 1
    db.refresh(stale_run)
    db.refresh(pending)
    db.refresh(filled)
    assert stale_run.status == "interrupted" and set(stale_run.order_ids) == {pending.id, filled.id}
    assert len(stale_run.decisions) == 2
    assert pending.status == "rejected" and "restarted" in pending.rejection_reason
    assert filled.status == "executed_sandbox"

    healthy_run = PaperAutomationRun(id="auto_healthy", workspace="alpha-lab", policy_version=2, trigger="scheduled", strategy="momentum", status="running", decisions=[], order_ids=[], actor=PAPER_AUTOMATION_ACTOR, external_order_sent=False)
    policy = db.get(PaperAutomationPolicy, "alpha-lab")
    policy.lease_owner = "healthy-other-replica"
    policy.lease_expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    db.add(healthy_run)
    db.commit()
    assert recover_interrupted_automation(db) == 0
    db.refresh(healthy_run)
    assert healthy_run.status == "running"
    db.close()
    assert client.get("/api/v1/audit/verify").json()["valid"] is True


def test_existing_position_policy_still_rejects_automation_orders(client):
    client.put("/api/v1/risk/policy", json={"maxPosition": 1, "maxDailyLoss": 2, "maxDrawdown": 12, "minSharpe": 0.8, "requireOos": True, "costStress": True, "demoOnly": True})
    client.put("/api/v1/paper/automation/policy", json=policy_payload(symbols=["NVDA"]))
    run = client.post("/api/v1/paper/automation/run").json()
    assert run["status"] == "completed" and run["orderIds"]
    decision = run["decisions"][0]
    assert decision["status"] == "rejected" and "exposure" in decision["reason"]
    order = next(order for order in client.get("/api/v1/paper/orders").json() if order["id"] == decision["orderId"])
    assert order["status"] == "rejected" and order["executedAt"] is None
