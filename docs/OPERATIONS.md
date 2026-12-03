# Operations and deployment runbook

## 1. Environment classes

| Mode | Data | Agents | Persistence | Intended use |
|---|---|---|---|---|
| Offline fixture | Illustrative hashed fixtures | Deterministic reference | SQLite or PostgreSQL | Product evaluation, CI, development |
| Public deterministic | SEC / Stooq / FRED snapshots | Deterministic generic review | SQLite or PostgreSQL | Adapter testing without model cost |
| Public model | SEC / Stooq / FRED snapshots | OpenAI-compatible endpoint | PostgreSQL recommended | Controlled research pilot |
| Live trading | **Not implemented** | **Not implemented** | **No route** | Deliberately unavailable |

The UI must not be used to infer which mode produced a result without checking the run's provider metadata. Every persisted run stores its provider, model, snapshot, source hashes, and tool traces.

## 2. Production checklist

1. Use PostgreSQL; SQLite is a development/test convenience.
2. Set `ENVIRONMENT=production`, `AUTO_CREATE_SCHEMA=false`, and two different strong API keys. Startup fails if they are absent or equal.
3. Set a URL-safe `POSTGRES_PASSWORD`, or URL-encode it before embedding it in `DATABASE_URL`.
4. Run `alembic upgrade head` before starting the API. The supplied Docker command does this automatically.
5. Put the service behind TLS, restrict network access to PostgreSQL, and use an organization-approved secret manager.
6. Do not put secrets in `VITE_*` variables. They become public frontend assets. Enter a key through Workspace Settings for a browser session, or place an approved identity proxy in front of the app.
7. Set an identifiable SEC user agent before enabling `DATA_PROVIDER=public`.
8. Configure real model token prices before relying on cost budgets. Keep model credentials server-side.
9. Run one scheduler-enabled API replica unless a distributed scheduler lock is added.
10. Back up PostgreSQL and test restoration. Audit hashes do not replace backups or WORM storage.
11. Scrape `/metrics` only on an approved observability network. Add authentication at the proxy if required by policy.
12. Keep live brokerage credentials out of the environment. There is no supported live-order configuration.

## 3. Deployment artifacts

### Compose

```bash
docker compose up --build -d
docker compose ps
curl http://localhost:8000/api/v1/health
```

PostgreSQL is private to the Compose network. The named volume is `postgres_data`. Do not remove it during an upgrade.

### CI/CD

`.github/workflows/ci.yml` runs frontend tests/build/audit, backend lint/tests/evaluation, a fresh migration, and a Docker image build. `.github/workflows/deploy.yml` publishes a SHA-tagged image to `ghcr.io/<owner>/abutron-research-os` on `main` or manual dispatch. Publishing an image is the CD artifact; target-host deployment remains environment-specific and must be connected by the operator.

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

## 5. Run recovery

On API startup, queued/running runs from the prior process are marked `failed` with an explicit interruption message. Their unfinished agent outputs also fail; no result is inferred. Start a new run after resolving the interruption.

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

The chain covers event type, actor, run ID, payload, previous hash, and canonical timestamp. Writes are serialized; PostgreSQL also uses an advisory transaction lock. Migrations install update/delete triggers, and the ORM rejects audit mutation.

If verification fails:

1. Stop research and paper-order writes.
2. Preserve the database and logs for investigation; do not rewrite events to repair the chain.
3. Check for out-of-band database access, restore/test procedures, and unauthorized credentials.
4. Restore from a known-good backup only under the organization's incident process.
5. Record the incident separately. Hash chaining is tamper evidence, not proof of actor identity or a substitute for external WORM retention.

## 7. Risk policy and paper-order safety

`GET /api/v1/risk/policy` is researcher-readable. `PUT /risk/policy`, `POST /risk/emergency-stop`, and `POST /risk/resume` require admin. Policy changes affect new backtests and order intents; unseen-data validation and demo-only routing cannot be disabled. Emergency stop liquidates internal positions at reference prices, moves the book to cash, and blocks new intents. Resume does not restore liquidated positions.

Order intents and research approvals are separate workflows. Only `workspace-admin` can approve a paper intent. Policy checks cover single-name exposure and simulated cash. Approval fills against the stored reference price, updates the internal position and cash, and records `external_order_sent: false`.

There is no broker adapter, FIX session, webhook, live OMS route, or credential path. Adding one requires a new security review, explicit product scope, and code changes; setting an environment variable cannot enable live trading.

## 8. Common frontend states

- **Persistent API online**: API requests use the same origin; Vite proxies them in development.
- **Offline fixture**: backend unreachable. Only local illustrative behavior is available.
- **401**: enter the correct session API key in Workspace Settings and reload the run view.
- **403 on order approval or audit verification**: an admin key is required.
- **Local-only backtest**: API persistence failed and the browser engine produced the result. It is not a server record.
- **Public source unavailable**: inspect the original link/provider error. No synthetic source is silently substituted.

## 9. Verification boundaries in this workspace

The local sandbox could run SQLite, mocked provider/model transports, frontend/backend tests, evaluation, Alembic migration, and Chromium workflows. It could not reach SEC/Stooq/FRED, call a hosted model, run Docker, or start a real PostgreSQL server. Treat those four deployment-specific paths as implemented but requiring environment verification before production use.
