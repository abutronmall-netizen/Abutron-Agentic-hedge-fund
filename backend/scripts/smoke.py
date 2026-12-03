from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request


def request(base_url: str, path: str, payload: dict | None = None) -> dict:
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if os.getenv("ABUTRON_ADMIN_KEY"):
        headers["X-API-Key"] = os.environ["ABUTRON_ADMIN_KEY"]
    req = urllib.request.Request(f"{base_url.rstrip('/')}{path}", data=body, headers=headers)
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
    audit = request(args.base_url, "/api/v1/audit/verify")
    assert audit["valid"] is True and audit["algorithm"] == "sha256-append-only-chain-v2"
    print(json.dumps({"passed": True, "runId": run["id"], "specialists": 6, "sources": len(run["sources"]), "auditVerified": True, "externalOrderSent": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
