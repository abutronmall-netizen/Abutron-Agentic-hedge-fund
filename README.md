# Abutron Research OS

A research-first investment workspace with a React/TypeScript frontend and a persistent FastAPI backend. Abutron coordinates bounded specialist research, hashed evidence snapshots, reproducible experiments, human approvals, deterministic portfolio scenarios, internal paper orders, and separately guarded MT5/cTrader broker-demo orders.

> **Safety boundary:** real-money routing is hard-locked. Broker-demo submission is also disabled by default and requires server opt-in, a real account connection check, per-account routing, risk limits, and explicit admin confirmation. No broker account is connected in this workspace; mocked adapter tests are not evidence of broker connectivity or fills. Demo market series and company fixtures are illustrative. Nothing here is investment advice or evidence of future performance. Research approvals and internal paper automation cannot create broker orders.

## Implemented capabilities

### Persistent research committee

- Six specialist workstreams: fundamental, macro, technical, sentiment, risk, and quant.
- Persistent runs, sources, agent outputs, tool traces, token usage, model cost, approvals, and audit events.
- Durable queued jobs with bounded retries, lease heartbeats, cancellation, crash/stale-lock recovery, and shutdown requeueing. PostgreSQL claims use `SKIP LOCKED`; healthy leases are not reset by another process starting.
- Sequential bounded orchestration with per-agent and overall timeouts, active-run limits, per-agent/per-run/workspace cost ceilings, and cancellation.
- Two agent providers:
  - `deterministic`: offline reference output, explicitly not represented as an LLM.
  - `openai`: an OpenAI-compatible `/chat/completions` client for a configured local or hosted model.
- Strict structured-output parsing, source-ID allowlists, numeric-claim checks, confidence bounds, and read-only tool traces.
- Custom ticker and research objective ticket. Public mode accepts SEC-mapped tickers; fixture mode is limited to NVDA, MSFT, and AVGO.
- Original-source links, content hashes, persisted human approval/change requests, JSON run artifacts, and authenticated investment-committee PDF packs.
- Workspace-scoped analyst comments, assigned review tasks with status/priority, saved run comparisons, and persistent notification/read state.

### Point-in-time evidence providers

- `fixture`: sealed, hashed, explicitly illustrative company evidence.
- `public`: read-only SEC issuer mappings, company facts and filings, Stooq daily prices, and FRED DGS10 observations.
- Provider responses are reduced to bounded excerpts, hashed, timestamped, and attached to a snapshot ID. Agents receive only that sealed bundle.
- Persistent provider caching, bounded retries/backoff, fresh/stale labels, and explicit stale-if-error behavior; stale data is never presented as fresh.
- Optional UTC evidence cutoff with published/valid/recorded provenance, fiscal-period filtering, and revision/adjustment-vintage warnings. Missing historical values remain unavailable rather than being backfilled from later evidence.
- Public mode requires an identifiable `PUBLIC_DATA_USER_AGENT` and fails visibly when evidence is unavailable. It does not invent sentiment when no news/transcript source exists.

Public mode is a current retrieval snapshot, **not** a real-time feed or a bitemporal historical database. SEC revisions, Stooq adjustments, vendor availability, rate limits, and source licensing still require production review.

### Backtesting and evaluation

- Persistent deterministic backtests on 504 synthetic weekday sessions.
- Momentum, mean-reversion, and breakout families; configurable lookback, threshold, turnover cost, and seed.
- One-session signal lag and fixed chronological 60% / 20% / 20% train/validation/test partitions.
- Out-of-sample Sharpe, annual return, drawdown, trade count, win rate, policy-driven validation gates, and an optional fifth 2× turnover-cost gate.
- Repeatable offline evaluation harness covering 18 specialist outputs, missing-evidence abstention, citations, numeric checks, read-only constraints, reproducibility, and cost sensitivity.
- Browser fallback remains available, but the UI labels it **local-only** and does not call it persistent.

The engine does not optimize parameters on the holdout. Repeated manual tuning on the same holdout would still contaminate it. There is no separate slippage/market-impact model, purged embargo, walk-forward optimizer, or real-market performance claim.

### Paper portfolio and sandbox orders

- Persistent simulated positions, cash, reference prices, exposure, day P&L, and order intents.
- First-order equity, AI-complex, rates, and liquidity scenarios calculated from position weights and betas.
- Order workflow: **intent → policy check → admin approval/rejection → internal sandbox fill**.
- Configurable single-name policy limit (5% by default), cash checks at submission and approval, cash accounting, and stable ledger ordering.
- Only admin identities can approve an order. Every fill records `external_order_sent: false`.
- Offline fixtures remain clearly separated from persistent API state.

### Autonomous internal paper trading

- A separate, admin-controlled policy can autonomously execute **paper-only simulated fills**. It does not bypass or replace the manual intent/approval workflow.
- Automation is disabled by default. Default caps are two executed trades per UTC day, $250 notional per order, and a 300-second cycle interval; admins may configure lower or bounded higher limits.
- Signals use the recorded NVDA/MSFT/AVGO fixture price series and the selected momentum or mean-reversion rule. This is not a broker feed, model forecast, or investment recommendation.
- Every cycle records a persistent run ID and an explicit decision for every configured symbol: executed, held, skipped, rejected, or blocked, with the triggering move, risk reason, quantity, and reference price where applicable.
- A workspace-scoped database lease prevents concurrent cycles. The worker executes only due enabled policies, while an admin can explicitly run a manual cycle. Worker availability is reported honestly in the UI. Startup recovery preserves prior fills, reconciles stale run/order lineage, rejects unfinished intents, and leaves healthy leases on other replicas untouched.
- Existing position limits, cash and daily-loss controls, stale-order rejection, and emergency halt remain mandatory. Emergency stop disables automation and clears its lease; resuming normal risk controls does not re-enable it.
- Automation orders are marked `autonomous-paper`, retain their run lineage, and may be filled only by their linked internal cycle. They cannot be human-approved through the manual order endpoint. Every run records `external_order_sent: false`.
- This path never selects an FP Markets or IC Markets account and cannot send an external order. Broker-demo integration is a separate, non-autonomous workflow described below.
- Configuration APIs and stop/run controls are admin-only. Researchers and viewers may read policy/history; every configuration, execution, rejection, and stop writes the workspace audit chain and creates a notification.

### Guarded MT5 and cTrader broker integration

- Configurable account aliases pair FP Markets or IC Markets with either platform, with independent server, demo/live label, symbol map, and order limits.
- Official MT5 terminal and cTrader Open API adapter paths support demo/live environment selection and read-only account checks. Live order validation/submission is refused by unconditional code-level locks; selecting a live adapter is not authorization to use real funds.
- Broker-demo submission defaults off at both server and account level. A fresh successful connection, unchanged validated intent, volume/notional/daily limits, and explicit admin confirmation are mandatory.
- Two-step workflow: **persist and validate intent → separately confirm one demo submission → reconcile**. Client order IDs and an atomic state claim provide idempotency; uncertain outcomes become `unknown` and cannot be blindly retried.
- MT5 verifies terminal account/server/trade mode, symbol volume/tick metadata, and `order_check`. cTrader authenticates application/account, uses fixed environment hosts, broker-provided lot metadata, normalized indicative trend-bar prices, execution-event distinctions, and paginated client-ID history lookup.
- Credentials are read only from server-side secret-reference prefixes. Account APIs never accept or return credential values. Connection state expires after 15 minutes and is reset by account configuration changes.
- Emergency stop disables broker-demo routing but never claims to cancel broker-side orders or liquidate broker accounts. Broker records do not alter the internal paper portfolio.
- The Portfolio page has a separate Broker connectivity section for account aliases, connection checks, routing, two-step orders, and reconciliation. No autonomous broker route exists.

See **[Broker integration and demo-validation runbook](docs/BROKERS.md)** for optional runtime installation, credential provisioning, API details, failure handling, and the unverified real-connectivity boundary.

### Controls and operations

- Persistent risk policy controlling backtest Sharpe/drawdown gates, single-name order limits, daily-loss order blocking, and optional 2× turnover-cost validation.
- Admin-only emergency stop that disables autonomous paper trading and broker-demo routing, liquidates only internal paper positions, moves the demo book to cash, and blocks new intents until explicit resume; liquidations are not silently restored and risk resume re-enables neither automation nor broker routing.
- OIDC bearer authentication using issuer/audience/signature/expiry validation, workspace allowlists, and highest-recognized-role group mapping; development-only demo identities and researcher/admin API-key compatibility remain available.
- Workspace isolation across research, collaboration, backtests, policies, positions, orders, notifications, jobs, and audit exports. Persistent atomic rate limits cover reads, writes, and research starts.
- Browser-session API key, OIDC bearer token, and demo workspace entry in Workspace Settings; credentials are stored in `sessionStorage`, not localStorage or source code. The UI does not implement an OIDC redirect/PKCE client.
- Workspace-bound SHA-256 audit hash v2 with legacy-v1 verification, serialized writes, PostgreSQL advisory locking, ORM mutation guards, and SQLite/PostgreSQL update/delete triggers in migrated deployments.
- Optional signed notification webhooks (`X-Abutron-Signature-256`) with persistent attempts/backoff and optional S3 audit export with SHA-256, event count, and chain-head manifest. Unconfigured external delivery fails visibly; local download is labeled separately.
- Source-hash verification whenever a run is serialized.
- Configurable nightly UTC scheduler with duplicate-run checks and a database/advisory scheduler lock.
- Structured JSON request logs, request IDs, security headers, and Prometheus metrics at `/metrics`.
- Alembic migrations, PostgreSQL Compose deployment, non-root Docker runtime, health checks, CI, and GHCR image publishing.
- Responsive React workspace with explicit online/offline/fixture labels and no silent real-data substitution.

## Quick start: full stack

Requirements: Node.js 22+, Python 3.11+, and npm.

```bash
npm ci
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
cp backend/.env.example backend/.env
```

Terminal 1 — API:

```bash
cd backend
../.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Terminal 2 — frontend:

```bash
npm run dev
```

Open `http://localhost:5173`. Vite proxies `/api` and `/metrics` to the backend. API documentation is at `http://localhost:8000/docs`.

The default configuration uses local SQLite, illustrative fixtures, and deterministic agents. No model key or external data credential is required. If the API is offline, the interface says so and offers only local illustrative workflows.

## PostgreSQL + Docker Compose

```bash
cp backend/.env.example .env
# Set a URL-safe POSTGRES_PASSWORD. Development defaults intentionally require no API key.
docker compose up --build
```

Open `http://localhost:8000`. The container serves the compiled frontend and API from one origin; PostgreSQL is not exposed on a host port. Data is retained in the `postgres_data` volume.

For a production-shaped deployment, set at least:

```dotenv
ENVIRONMENT=production
POSTGRES_PASSWORD=use-a-long-url-safe-secret
ABUTRON_RESEARCHER_KEY=use-a-different-long-secret
ABUTRON_ADMIN_KEY=use-another-long-secret
AUTO_CREATE_SCHEMA=false
```

The container runs `alembic upgrade head` before Uvicorn starts. Durable jobs run in the API worker by default (`WORKER_ENABLED=true`, `JOB_INLINE_EXECUTION=false`). Keep scheduler execution on one replica as an operational safeguard even though a database lock is present; run migrations as one controlled job. Put the API behind TLS and an organization-approved identity/network layer before exposing it to users.

## Vercel + managed PostgreSQL

`vercel.json` serves the Vite build and routes API requests to `api/index.py`; `requirements.txt` contains the Python function dependencies. Configure `DATABASE_URL` or `POSTGRES_URL` with a managed PostgreSQL database such as Neon. Provider-style `postgres://` and `postgresql://` URLs are normalized to the psycopg driver, and Vercel uses `NullPool` by default.

`bash scripts/vercel-build.sh` compiles the frontend and runs `alembic upgrade head` using `DATABASE_URL_UNPOOLED`, `POSTGRES_URL_NON_POOLING`, `DATABASE_URL`, or `POSTGRES_URL`; it refuses deployment when no database URL is present. Set `AUTO_CREATE_SCHEMA=false`, production authentication, `JOB_INLINE_EXECUTION=true`, and `WORKER_ENABLED=false`, and avoid concurrent migration/deploy jobs. Vercel has no continuous application worker: the paper automation scheduler is forcibly disabled there even if its environment flag is true. The UI reports **manual cycles only**; an admin can still explicitly run a persistent internal paper cycle. This configuration does not connect FP Markets, IC Markets, broker-hosted demo accounts, or real funds. No hosted Vercel/Neon deployment result is implied by these files.

## Authentication and collaboration

For an OIDC pilot, configure the server and put the UI behind your organization's approved PKCE/token flow:

```dotenv
AUTH_MODE=oidc
OIDC_ISSUER=https://identity.example.com/
OIDC_JWKS_URL=https://identity.example.com/.well-known/jwks.json
OIDC_AUDIENCE=abutron-research
OIDC_WORKSPACE_ALLOWLIST=alpha-lab,beta-lab
OIDC_ADMIN_GROUP=abutron-admins
OIDC_RESEARCHER_GROUP=abutron-researchers
```

Tokens must contain `sub`, `iat`, and `exp`, plus the configured workspace and groups claims. Recognized groups are `abutron-admins`, `abutron-approvers`, `abutron-researchers`, and `abutron-viewers`; the most privileged recognized role wins. The browser accepts a short-lived bearer token for the current tab but does not perform the OIDC authorization-code flow itself. In API-key mode, use separate researcher/admin keys. `X-Demo-Role` and `X-Workspace` identity headers are only trusted when no API keys are configured and must not be exposed as a production identity mechanism.

Comments and comparisons are available to analyst/admin roles. Task status changes are restricted to the assignee or an administrator. Research brief approval requires approver/admin; risk changes and paper-order approval require admin.

## Optional real model provider

Configure server-side only:

```dotenv
AGENT_PROVIDER=openai
MODEL_BASE_URL=http://localhost:11434/v1
MODEL_NAME=your-model
MODEL_API_KEY=your-server-side-key
MODEL_TIMEOUT_SECONDS=45
MODEL_MAX_OUTPUT_TOKENS=1400
MODEL_COST_BUDGET_USD=0.25
RUN_COST_BUDGET_USD=1.00
MODEL_INPUT_COST_PER_MILLION=0
MODEL_OUTPUT_COST_PER_MILLION=0
RUN_TIMEOUT_SECONDS=300
MAX_ACTIVE_RUNS=3
```

Set provider-specific token prices so cost limits are meaningful. A zero price records usage but represents zero configured cost. Model output is treated as untrusted: malformed JSON, unknown citations, unsupported numeric claims, invalid confidence, timeout, and budget failures fail the run instead of inserting fixture output.

## Optional public-data provider

```dotenv
DATA_PROVIDER=public
PUBLIC_DATA_USER_AGENT=AbutronResearch/0.2 your-real-contact@example.com
AGENT_PROVIDER=openai
```

`AGENT_PROVIDER=deterministic` also works in public mode, but produces deliberately generic evidence-review summaries, not LLM analysis. No news vendor is configured, so sentiment abstains. Outbound access to SEC, Stooq, and FRED must be allowed by your deployment environment.

## Autonomous paper operation

On long-running deployments, the background paper worker is available by default, but it does nothing until an admin explicitly enables a workspace policy. Vercel/serverless deployments are manual-cycle-only:

```dotenv
PAPER_AUTOMATION_WORKER_ENABLED=true
```

In **Portfolio → Autonomous paper trading**, configure the fixture strategy/symbols, order-notional cap, UTC daily trade cap, and interval. Select **Enable automation**, then optionally **Run paper cycle now**. The persistent decision ledger records each symbol's outcome and the exact absence of an external order. **Stop automation** only disables the autonomous worker policy; ordinary manually approved paper orders remain available.

For one-shot CLI smoke/testing, call `run_due_automation_once()` from `app.services.paper_automation`; it executes only due enabled policies and uses the same lease and risk controls as the background worker. Do not run more application replicas than your operational database/audit design supports. These controls are paper-only and do not constitute a production real-money execution system.

## Scheduler

```dotenv
SCHEDULER_ENABLED=true
SCHEDULER_TIME_UTC=02:30
SCHEDULER_TICKERS=NVDA,MSFT
```

The server scheduler creates and executes a persistent `Scheduled full company analysis` run for each configured ticker after the daily UTC boundary, with a same-objective/day duplicate check. Workspace Settings displays this authoritative schedule. Browser reminder toggles are local preferences and never dispatch agents.

## Notifications, PDFs, and audit export

Research completion/failure creates persistent in-app notifications. Optionally set `NOTIFICATION_WEBHOOK_URL` and `NOTIFICATION_WEBHOOK_SECRET`; deliveries include an HMAC-SHA256 signature and retry at most five times with persistent state. No email or Slack delivery is implied.

Completed runs expose an authenticated IC PDF. The Activity page's local JSON download and external S3 export are separate actions. For S3, configure `AUDIT_EXPORT_S3_BUCKET`, region, credentials through the normal AWS credential chain, and an organization-approved bucket policy/Object Lock configuration. The application verifies the chain, uploads a canonical JSON manifest, and records its SHA-256 and chain head. `AUDIT_EXPORT_RETENTION_DAYS` is export metadata, **not** proof that retention or WORM is enforced. Without a bucket, the export endpoint returns an explicit error rather than claiming external delivery.

## Controlled live canary

Offline evaluation is not a live quality or investment-performance result. Only after configuring public providers, a real OpenAI-compatible model, provider prices, and an identifiable SEC user agent, an operator can explicitly run:

```bash
cd backend
../.venv/bin/python scripts/canary.py \
  --live --tickers NVDA,MSFT --max-cost-usd 1.00 \
  --output ../artifacts/live-canary.json
```

The command requires `--live`, `DATA_PROVIDER=public`, `AGENT_PROVIDER=openai`, 1–10 issuers, and a positive cost ceiling. It records provider/model failures per issuer. No live canary was run in this workspace; no external model cost or quality result is claimed.

## Verification

```bash
npm test
npm run build
npm audit --audit-level=high
.venv/bin/pytest -q backend
.venv/bin/ruff check backend
cd backend && ../.venv/bin/python -m scripts.evaluate
```

Latest local verification:

- Frontend production build passed; 15/15 Vitest tests passed, including broker client-order-ID contracts.
- Backend 73/73 pytest tests passed; Ruff passed, including atomic concurrent rate-limit, autonomous-paper lease/stop, broker demo/live locks, mocked MT5/cTrader contracts, idempotent submission, reconciliation, workspace-isolation, interrupted-run recovery, and serverless-worker guard coverage.
- Offline evaluation passed all specialist, abstention/backtest, and 13/13 adversarial cases. This is isolated/mock evidence, not live-model or investment-performance evidence.
- Fresh Alembic migration matched the models; legacy upgrade/backfill, hash-v1 preservation, job requeueing, and unsafe v2 downgrade refusal passed.
- The pre-broker baseline Chromium end-to-end suite passed 25 checks covering research, approvals, source hashes, JSON/PDF exports, collaboration, comparisons, notifications, manual sandbox orders, scheduled autonomous paper fills, daily-cap skips, explicit automation stop, scenarios, backtests, persistent risk edits, emergency-stop confirmation, audit verification, explicit unconfigured-S3 refusal, navigation persistence, mobile overflow, and unexpected browser/HTTP errors.
- A focused post-integration Chromium check passed 6 checks covering locked/disabled broker API state, honest empty UI, generic alias controls with cancel/no persistence, desktop/mobile overflow, and unexpected browser/HTTP errors. The earlier 25-check fullstack result predates broker integration.
- Public provider, OIDC, webhook, S3, OpenAI-compatible, MT5, and cTrader transports were tested with isolated/mocked responses. No live SEC/Stooq/FRED request, hosted-model call, live canary, real broker connection/order/reconciliation/fill, container build, or local PostgreSQL server run was possible in this sandbox. CI is configured to exercise PostgreSQL and Compose; its remote result is tracked separately.

## Project layout

```text
src/
├── api.ts                 # Typed same-origin API client
├── serverResearch.ts      # Persistent-run → display-model mapping and tests
├── components/            # Navigation, charts, research/backtest/order tickets
├── pages/                 # Research, portfolio, experiments, backtests, risk, audit
├── research.ts            # Browser deterministic backtest fallback
├── portfolioMath.ts       # Tested local scenario fallback
└── styles.css             # Responsive visual system

backend/
├── app/agents/            # Deterministic/OpenAI providers and output validation
├── app/data/              # Fixture and SEC/Stooq/FRED adapters
├── app/services/          # Orchestration, backtests, portfolio, scheduler, evaluation
├── app/models.py          # SQLAlchemy persistence and audit guards
├── app/api.py             # Versioned REST API
├── app/main.py            # Lifecycle, recovery, metrics, static production frontend
├── migrations/            # Alembic schema migrations
├── scripts/evaluate.py    # Offline evaluation harness
└── tests/                 # API, RBAC, orchestration, providers, audit, math tests

Dockerfile                 # Frontend build + non-root Python runtime
docker-compose.yml         # API + private PostgreSQL volume
.github/workflows/         # CI evaluation/build and GHCR publishing
```

## API map

- `GET /api/v1/health`, `/auth/session`, `/system/config`
- `GET|POST /api/v1/research/runs`
- `GET /api/v1/research/runs/{id}`
- `POST /api/v1/research/runs/{id}/approval`, `/cancel`
- `GET|POST /api/v1/research/runs/{id}/comments`, `POST /research/runs/{id}/tasks`
- `GET /research/runs/{id}/ic-pack.pdf`, `GET /research/compare`
- `GET|POST /research/comparisons`, `GET /research/comparisons/{id}`
- `GET /api/v1/review/tasks`, `PATCH /review/tasks/{id}`, `GET /jobs` (jobs are admin-only)
- `GET|POST /api/v1/backtests`, `GET /backtests/{id}`
- `GET /api/v1/portfolio/demo`, `/portfolio/scenarios`
- `GET|POST /api/v1/paper/orders`
- `POST /api/v1/paper/orders/{id}/decision` — admin only
- `GET|PUT /api/v1/paper/automation/policy`, `POST /paper/automation/run`, `/stop` — writes are admin only
- `GET /api/v1/brokers/capabilities`, `/brokers/accounts`, `/brokers/orders`
- `POST /api/v1/brokers/accounts`, `POST /brokers/accounts/{id}/check`, `/routing`, `/orders/validate` — admin only
- `POST /api/v1/brokers/orders/{id}/submit`, `/reconcile` — admin only
- `GET|PUT /api/v1/risk/policy` — writes are admin only
- `POST /api/v1/risk/emergency-stop`, `/risk/resume` — admin only
- `GET /api/v1/audit/events`
- `GET /api/v1/audit/verify` — admin only
- `GET /api/v1/notifications`, `POST /notifications/{id}/read`
- `POST /api/v1/audit/exports` — admin only, requires S3 configuration
- `GET /metrics`, interactive docs at `/docs`

See [`docs/OPERATIONS.md`](docs/OPERATIONS.md) for deployment and incident procedures, and [`docs/PRODUCT-REFERENCES.md`](docs/PRODUCT-REFERENCES.md) for the supplied design/research references.
