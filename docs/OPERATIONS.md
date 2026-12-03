# Operations and deployment runbook

## 1. Environment classes

| Mode | Data | Agents | Persistence | Intended use |
|---|---|---|---|---|
| Offline fixture | Illustrative hashed fixtures | Deterministic reference | SQLite or PostgreSQL | Product evaluation, CI, development |
| Public deterministic | SEC / Stooq / FRED snapshots | Deterministic generic review | SQLite or PostgreSQL | Adapter testing without model cost |
| Public model | SEC / Stooq / FRED snapshots | OpenAI-compatible endpoint | PostgreSQL recommended | Controlled research pilot |
| Autonomous paper | Recorded fixture prices | Momentum / mean-reversion fixtures | SQLite or PostgreSQL | Explicitly enabled internal simulation |
| Guarded broker-hosted demo | Broker account data only; cTrader M1 reference or MT5 tick | Not applicable; no agent route | Broker accounts/orders in PostgreSQL recommended | Explicit admin validation/submission after runtime setup |
| Live account check | Read-only MT5/cTrader account snapshot | Not applicable | Connection metadata only | Live order routing remains hard-locked |
| Live trading | **Locked in code** | **Not applicable** | **No live orders permitted** | Requires later explicit unlock and code change |

The UI must not be used to infer which mode produced a result without checking the run's provider metadata. Every persisted run stores its provider, model, snapshot, source hashes, and tool traces.

## 2. Production checklist

1. Use PostgreSQL; SQLite is a development/test convenience.
2. Set `ENVIRONMENT=production` and `AUTO_CREATE_SCHEMA=false`. Configure either OIDC (`AUTH_MODE=oidc`, issuer and JWKS URL) or two different strong API keys. Startup fails if the selected production authentication configuration is incomplete.
3. Set a URL-safe `POSTGRES_PASSWORD`, or URL-encode it before embedding it in `DATABASE_URL`.
4. Run `alembic upgrade head` before starting the API. The supplied Docker command does this automatically.
5. Put the service behind TLS, restrict network access to PostgreSQL, and use an organization-approved secret manager.
6. Do not put secrets in `VITE_*` variables. They become public frontend assets. Enter a key or short-lived OIDC bearer token through Workspace Settings for a browser session, or place an approved identity/PKCE flow in front of the app. The built-in UI does not perform an OIDC redirect flow.
7. Set an identifiable SEC user agent before enabling `DATA_PROVIDER=public`.
8. Configure real model token prices before relying on cost budgets. Keep model credentials server-side.
9. Keep scheduler execution on one replica as an operational safeguard even though PostgreSQL advisory/SQLite database locks and duplicate checks are implemented. Durable jobs use bounded leases and PostgreSQL `SKIP LOCKED`.
10. Back up PostgreSQL and test restoration. Audit hashes do not replace backups or WORM storage. If external audit export is enabled, configure and independently verify the S3 bucket policy/Object Lock; application retention metadata is not enforcement.
11. Scrape `/metrics` only on an approved observability network. Add authentication at the proxy if required by policy.
12. Keep `BROKER_DEMO_EXECUTION_ENABLED=false` except during an approved broker-demo validation window. Provision account-specific secret prefixes only on the secured broker runtime, install the optional official runtime, and follow [the broker runbook](BROKERS.md). Live order routing is hard-locked even if live read-only account credentials are configured. `PAPER_AUTOMATION_WORKER_ENABLED` controls only the internal paper scheduler and cannot select a broker or real funds.

## 3. Deployment artifacts

### Compose

```bash
docker compose up --build -d
docker compose ps
curl http://localhost:8000/api/v1/health
```

PostgreSQL is private to the Compose network. The named volume is `postgres_data`. Do not remove it during an upgrade.

### CI/CD

`.github/workflows/ci.yml` runs frontend tests/build/audit, backend lint/tests/evaluation, fresh SQLite and PostgreSQL migrations, a PostgreSQL API test pass, a Docker image build, and a Compose health smoke test. `.github/workflows/deploy.yml` publishes a SHA-tagged image to `ghcr.io/<owner>/abutron-research-os` on `main` or manual dispatch. Publishing an image is the CD artifact; target-host deployment remains environment-specific and must be connected by the operator.

### Image promotion

1. Verify CI for the exact commit SHA.
2. Review the migration diff and backup the target database.
3. Deploy the SHA-tagged image rather than mutable `latest` where possible.
4. Run database migrations once. Avoid concurrent migration jobs.
5. Check `/api/v1/health`, authentication, audit verification, and one deterministic fixture research run.
6. Enable public/model providers only after their network and secret checks pass.

## 4. Monitoring

The API emits JSON logs containing timestamp, request ID, method, route template, status, and duration. Prometheus series include:

- `abutron_http_requests_total{method,path,status}`
- `abutron_http_request_seconds{method,path}`

Recommended alerts:

- Health endpoint unavailable or database not ready.
- Sustained 5xx responses or p95 latency above the deployment SLO.
- Repeated `research.failed` / `agent.failed` audit events.
- Any failed `/audit/verify` response.
- Repeated 401/403 responses, which may indicate a misconfigured client or unauthorized access.
- Scheduler-enabled replica count greater than one.
- Model usage approaching the configured per-run budget.

Provider payloads and model keys are not included in request logs. Source excerpts and agent summaries are persisted research data and must inherit the deployment's data-retention policy.

## 5. Durable jobs and run recovery

Research starts return `202 Accepted` with a persisted run/job. With `JOB_INLINE_EXECUTION=false` and `WORKER_ENABLED=true`, the background worker claims queued jobs, heartbeats the lease, and records attempts/errors. PostgreSQL uses `SKIP LOCKED`; do not run unbounded worker replicas without capacity and provider-rate planning.

User cancellation remains cancelled. On graceful worker shutdown, unfinished work is requeued with prior partial evidence/outputs discarded. Startup recovery leaves a healthy active lease alone, requeues stale/interrupted work within the retry ceiling, and fails jobs that exhausted recovery attempts. A stale lock does not permit old partial output to become a completed result. Inspect `GET /api/v1/jobs` as admin, the run error, tool traces, and audit events.

A run can fail closed for:

- Unsupported fixture ticker or missing SEC issuer mapping.
- Public provider timeout, insufficient history, or unidentified user agent.
- Model timeout, malformed JSON, unknown source citation, invalid confidence, unsupported number, or budget ceiling.
- Overall run deadline or application restart.
- Source-hash mismatch when reading the persisted run.

Inspect `run.error`, agent `tool_trace`, and audit events. Do not replace a failed run with demo output in an operational dashboard.

## 6. Audit verification

An admin can call:

```bash
curl -H "X-API-Key: $ABUTRON_ADMIN_KEY" http://localhost:8000/api/v1/audit/verify
```

The chain covers event type, workspace, actor, run ID, payload, previous hash, hash version, and canonical timestamp. New events use workspace-bound hash v2; migrated legacy v1 events remain verifiable. Writes are serialized; PostgreSQL also uses an advisory transaction lock. Migrations install update/delete triggers, and the ORM rejects audit mutation. Downgrading a chain containing v2 events is refused because it would invalidate hash semantics.

If verification fails:

1. Stop research, manual paper-order writes, and autonomous paper policies.
2. Preserve the database and logs for investigation; do not rewrite events to repair the chain.
3. Check for out-of-band database access, restore/test procedures, and unauthorized credentials.
4. Restore from a known-good backup only under the organization's incident process.
5. Record the incident separately. Hash chaining is tamper evidence, not proof of actor identity or a substitute for external WORM retention.

### External audit exports

`POST /api/v1/audit/exports` is admin-only. It verifies the chain, exports only the caller's workspace, uploads canonical JSON with SHA-256/event-count/chain-head metadata to the configured S3 bucket, and persists an export record. The endpoint refuses unconfigured local-only delivery and refuses a broken chain. The Activity page's browser JSON download is explicitly a separate local action.

Before relying on exports for retention, verify bucket ownership, encryption, credentials, region/endpoint, network policy, versioning/Object Lock, retention, and restore procedures. `AUDIT_EXPORT_RETENTION_DAYS` is included as manifest metadata and does not configure S3 Object Lock. Signed notification webhooks are a separate integration and likewise require endpoint/secret verification.

## 7. Risk policy and paper-order safety

`GET /api/v1/risk/policy` is researcher-readable. `PUT /risk/policy`, `POST /risk/emergency-stop`, and `POST /risk/resume` require admin. Policy changes affect new backtests and order intents; unseen-data validation and demo-only routing cannot be disabled. Emergency stop disables paper automation and clears its lease, liquidates internal positions at reference prices, moves the book to cash, and blocks new intents. Resume does not restore liquidated positions or re-enable automation.

Order intents and research approvals are separate workflows. Only admin identities can approve a manual paper intent; linked internal automation orders can be filled only by their guarded automation cycle. Research briefs can be approved by approver/admin, and risk-policy changes remain admin-only. Policy checks cover single-name exposure and simulated cash. Approval fills against the stored reference price, updates the internal position and cash, and records `external_order_sent: false`.

MT5 and cTrader adapters now provide a separate, guarded broker-demo order path. External demo submission is disabled by default and requires both `BROKER_DEMO_EXECUTION_ENABLED=true` and per-account routing after a fresh real connection check. Only an admin can validate and then explicitly confirm an order. Client-order-ID idempotency, atomic submission claims, unknown-outcome recovery, and reconciliation are mandatory; there is no automatic broker retry or agent route. Real-money order routing is hard-locked and cannot be enabled by configuration. See [BROKERS.md](BROKERS.md).

Emergency stop disables broker-demo routing as well as internal paper automation. It does not cancel broker-side orders or liquidate broker accounts, and risk resume does not re-enable broker routing. Broker executions do not update the internal paper portfolio.

### Autonomous paper-only cycles

On long-running deployments, the paper automation worker is available by default (`PAPER_AUTOMATION_WORKER_ENABLED=true`) but every workspace policy starts disabled. Vercel/serverless forces the worker off and supports admin-triggered manual paper cycles only. Only an admin can enable/configure/stop a policy or manually trigger a cycle. The policy and run endpoints never accept broker credentials, account IDs, or a live/demo routing destination. Fixture symbols, reference prices, and strategies are illustrative; no FP Markets or IC Markets session is opened.

Default limits are two executed trades per UTC day, $250 notional per order, and 300 seconds between scheduled cycles. Existing position, cash, daily-loss, and emergency-halt checks apply before every fill. The database lease prevents two cycles for the same workspace; losing that lease blocks remaining fills. Ordinary manually approved orders retain their separate admin-only route, and interrupted automation intents cannot be approved by a person.

Review `GET /api/v1/paper/automation/policy` and `/paper/automation/runs` with an admin credential. Each run contains the trigger, policy version, service actor, every symbol decision, reason, linked orders, and `externalOrderSent: false`. Automation orders have `approvalType: autonomous-paper`; a pending automation intent is a recovery item, not an ordinary approval queue item.

At startup, runs marked `running` without a healthy workspace lease are finalized as `interrupted`. Their linked orders are restored to the run ledger, completed sandbox fills are preserved, unfinished intents are rejected, and audit/notification records are written. A running cycle protected by another replica's unexpired lease is left untouched.

For shutdown:

1. Call `POST /api/v1/paper/automation/stop`; confirm `enabled: false` and `leaseActive: false`.
2. Inspect recent runs and `paper.automation.order.blocked` audit events for any interrupted orders. Do not manually approve those intents.
3. Investigate `lastError`, notifications, and run status before enabling again.
4. Emergency stop also disables automation and clears the lease. `/risk/resume` deliberately leaves automation disabled; an admin must explicitly opt in again.

Before enabling this in a pilot, verify the UTC day/trade counters after restart, policy caps, concurrent-worker lease behavior on PostgreSQL, emergency stop, and audit-chain verification. This is internal accounting, not a broker demo, a best-execution system, or evidence of investment performance.

## 8. Common frontend states

- **Persistent API online**: API requests use the same origin; Vite proxies them in development.
- **Offline fixture**: backend unreachable. Only local illustrative behavior is available.
- **401**: enter the correct session API key in Workspace Settings and reload the run view.
- **403 on order approval or audit verification**: an admin identity is required. Brief approval requires approver/admin; task updates require assignee/admin.
- **OIDC 401/403**: validate issuer, audience, JWKS reachability, token expiry, workspace allowlist, and recognized role groups. Do not substitute demo headers for signed claims.
- **Local-only backtest**: API persistence failed and the browser engine produced the result. It is not a server record.
- **Public source unavailable**: inspect the original link/provider error. No synthetic source is silently substituted.
- **Stale cached evidence**: the provider failed and a previously recorded response is within the configured stale-if-error window. It is labeled stale; investigate provider health rather than treating it as current.
- **Historical cutoff**: SEC facts/filings and FRED observations are filtered by the requested UTC cutoff and reporting/fiscal period. Public retrieval is not a complete bitemporal archive; revisions, Stooq adjustment vintage, unavailable history, and missing sentiment remain disclosed limitations.

## 9. Verification boundaries in this workspace

The broker-phase sandbox ran SQLite fresh/legacy Alembic migrations, 73 backend tests, 15 frontend tests, production build, offline/adversarial evaluation, mocked provider/OIDC/webhook/S3/model/MT5/cTrader transports, and a focused 6-check Chromium broker UI pass. The earlier fullstack 25-check browser result predates broker integration. It could not reach SEC/Stooq/FRED, call a hosted model, run a live canary, run Docker, start a real PostgreSQL server, or connect a real MT5/cTrader account. CI is configured for PostgreSQL and Compose verification; inspect its result for the exact commit before promotion. External identity, notification, S3 retention, public-data/model quality, investment performance, real broker connectivity/execution/reconciliation, and live trading are not established by these local checks. Live order routing remains hard-locked.
