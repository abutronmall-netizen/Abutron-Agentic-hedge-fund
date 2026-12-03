from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request


def request(base_url: str, path: str, payload: dict | None = None, method: str | None = None) -> dict:
    body = json.dumps(payload).encode() if payload is not None else None
    method = method or ("POST" if body is not None else "GET")
    headers = {"Content-Type": "application/json"}
    if os.getenv("ABUTRON_ADMIN_KEY"):
        headers["X-API-Key"] = os.environ["ABUTRON_ADMIN_KEY"]
    req = urllib.request.Request(f"{base_url.rstrip('/')}{path}", data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"{path} returned {error.code}: {error.read().decode()[:1000]}") from error


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline fixture/deterministic deployment smoke test; never sends external trades")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--timeout", type=float, default=90)
    args = parser.parse_args()
    health = request(args.base_url, "/api/v1/health")
    assert health["status"] == "ok" and health["database"] == "ready"
    assert health["dataProvider"] == "fixture" and health["agentProvider"] == "deterministic"
    assert health["liveTrading"] is False and health["paperExecution"] == "sandbox-only"
    run = request(args.base_url, "/api/v1/research/runs", {"ticker": "NVDA", "objective": "Deployment smoke · offline fixture"})
    deadline = time.monotonic() + args.timeout
    while run["status"] in {"queued", "running"} and time.monotonic() < deadline:
        time.sleep(0.5)
        run = request(args.base_url, f"/api/v1/research/runs/{run['id']}")
    assert run["status"] == "succeeded", f"Research smoke did not complete: {run.get('error') or run['status']}"
    assert len(run["agents"]) == 6 and all(agent["status"] == "complete" for agent in run["agents"])
    assert run["sources"] and all(len(source["content_hash"]) == 64 for source in run["sources"])
    policy = request(args.base_url, "/api/v1/paper/automation/policy", {"enabled": True, "strategy": "momentum", "symbols": ["NVDA", "MSFT", "AVGO"], "maxOrderNotional": 250, "maxTradesPerDay": 2, "intervalSeconds": 300}, method="PUT")
    assert policy["enabled"] is True and policy["liveTrading"] is False and policy["brokerDemoConnected"] is False
    automation = request(args.base_url, "/api/v1/paper/automation/run", {})
    assert automation["status"] == "completed" and automation["externalOrderSent"] is False
    assert len(automation["decisions"]) == 3 and len(automation["orderIds"]) <= 2
    assert all(decision["status"] != "executed_sandbox" for decision in automation["decisions"]) or automation["orderIds"]
    assert all(decision["externalOrderSent"] is False and decision["reason"] for decision in automation["decisions"])
    stopped = request(args.base_url, "/api/v1/paper/automation/stop", {})
    assert stopped["enabled"] is False and stopped["leaseActive"] is False
    audit = request(args.base_url, "/api/v1/audit/verify")
    assert audit["valid"] is True and audit["algorithm"] == "sha256-append-only-chain-v2"
    print(json.dumps({"passed": True, "runId": run["id"], "specialists": 6, "sources": len(run["sources"]), "automationRunId": automation["id"], "automationDecisions": len(automation["decisions"]), "automationOrders": len(automation["orderIds"]), "automationStopped": True, "auditVerified": True, "externalOrderSent": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
