# Abutron Research OS

A research-first investment workspace with a React/TypeScript frontend and a persistent FastAPI backend. Abutron coordinates bounded specialist research, hashed evidence snapshots, reproducible experiments, human approvals, deterministic portfolio scenarios, and sandbox-only paper orders.

> **Safety boundary:** there is no brokerage integration and no live-order route. Demo market series and company fixtures are illustrative. Nothing here is investment advice or evidence of future performance. A research approval never creates an order; a paper-order approval can only update the internal simulated ledger.

## Implemented capabilities

### Persistent research committee

- Six specialist workstreams: fundamental, macro, technical, sentiment, risk, and quant.
- Persistent runs, sources, agent outputs, tool traces, token usage, model cost, approvals, and audit events.
- Sequential bounded orchestration with per-agent and overall timeouts, active-run limits, per-agent and per-run cost ceilings, cancellation, and restart recovery.
- Two agent providers:
  - `deterministic`: offline reference output, explicitly not represented as an LLM.
  - `openai`: an OpenAI-compatible `/chat/completions` client for a configured local or hosted model.
- Strict structured-output parsing, source-ID allowlists, numeric-claim checks, confidence bounds, and read-only tool traces.
- Custom ticker and research objective ticket. Public mode accepts SEC-mapped tickers; fixture mode is limited to NVDA, MSFT, and AVGO.
- Original-source links, content hashes, persisted human approval/change requests, and actual run-artifact export.

### Point-in-time evidence providers

- `fixture`: sealed, hashed, explicitly illustrative company evidence.
- `public`: read-only SEC issuer mappings, company facts and filings, Stooq daily prices, and FRED DGS10 observations.
- Provider responses are reduced to bounded excerpts, hashed, timestamped, and attached to a snapshot ID. Agents receive only that sealed bundle.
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

### Controls and operations

- Persistent risk policy controlling backtest Sharpe/drawdown gates, single-name order limits, daily-loss order blocking, and optional 2× turnover-cost validation.
- Admin-only emergency stop that liquidates only internal paper positions, moves the demo book to cash, and blocks new intents until explicit resume; liquidations are not silently restored.
- Optional researcher/admin `X-API-Key` authentication with distinct permissions. Production requires two different keys.
- Browser session key entry in Workspace Settings; keys are stored in `sessionStorage`, not localStorage or source code.
- Append-only SHA-256 audit chain, serialized writes, PostgreSQL advisory locking, ORM mutation guards, and SQLite/PostgreSQL update/delete triggers in migrated deployments.
- Source-hash verification whenever a run is serialized.
- Configurable nightly UTC scheduler with duplicate-run checks for the configured coverage.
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

The container runs `alembic upgrade head` before Uvicorn starts. Keep one scheduler-enabled API replica unless you add a distributed scheduler lock. Put the API behind TLS and an organization-approved identity/network layer before exposing it to users.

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

## Scheduler

```dotenv
SCHEDULER_ENABLED=true
SCHEDULER_TIME_UTC=02:30
SCHEDULER_TICKERS=NVDA,MSFT
```

The server scheduler creates and executes a persistent `Scheduled full company analysis` run for each configured ticker after the daily UTC boundary, with a same-objective/day duplicate check. Workspace Settings displays this authoritative schedule. Browser reminder toggles are local preferences and never dispatch agents.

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

- Frontend production build passed; 12/12 Vitest tests passed.
- Backend 27/27 pytest tests passed; Ruff passed.
- Offline evaluation passed all three suites.
- Fresh Alembic migration created all expected tables.
- Chromium end-to-end suite passed 14 checks covering research, approvals, source hashes, exports, sandbox orders, scenarios, backtests, persistent risk edits, emergency-stop confirmation, audit verification, mobile overflow, and console errors.
- Public provider and OpenAI-compatible transport were tested with mocked responses. No live SEC/Stooq/FRED request, hosted-model call, container build, or PostgreSQL server run was possible in this sandbox. Docker builds run in CI where Docker is available.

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
- `GET|POST /api/v1/backtests`, `GET /backtests/{id}`
- `GET /api/v1/portfolio/demo`, `/portfolio/scenarios`
- `GET|POST /api/v1/paper/orders`
- `POST /api/v1/paper/orders/{id}/decision` — admin only
- `GET|PUT /api/v1/risk/policy` — writes are admin only
- `POST /api/v1/risk/emergency-stop`, `/risk/resume` — admin only
- `GET /api/v1/audit/events`
- `GET /api/v1/audit/verify` — admin only
- `GET /metrics`, interactive docs at `/docs`

See [`docs/OPERATIONS.md`](docs/OPERATIONS.md) for deployment and incident procedures, and [`docs/PRODUCT-REFERENCES.md`](docs/PRODUCT-REFERENCES.md) for the supplied design/research references.
