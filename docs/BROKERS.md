# MT5 and cTrader integration

## Current state and hard boundary

This release contains adapter implementations, persistence, admin APIs, a separate broker UI, and mocked contract tests for MetaTrader 5 and cTrader. **No real broker account has been connected in this workspace.** No broker-hosted execution, reconciliation, or fill is claimed by the test suite.

- Internal paper automation and broker orders are separate persistence and execution paths.
- Broker-demo submission is disabled by default. Live order routing is hard-locked in `backend/app/services/brokers/base.py` and independently checked in the orchestration service and adapters.
- There is no environment variable, API input, account alias, research approval, or agent tool that unlocks real-money routing.
- Live accounts may be configured for an explicitly labelled read-only connection check. Live order validation and submission are refused.
- Neither research agents nor autonomous paper policies can select a broker account or submit a broker order.

## Account aliases

An account alias can pair either `fp_markets` or `ic_markets` with either `mt5` or `ctrader`. The alias also stores the exact MT5 server where applicable, a demo/live label, symbol mappings, and account-specific order limits. There is no fixed broker-to-platform assignment.

Only a **credential secret-reference prefix** is persisted. Credential values never belong in the browser, account API payloads, database, logs, or source control.

For a prefix such as `ABUTRON_FP_DEMO`, provision these variables directly in the secured broker runtime:

| Platform | Required variables |
|---|---|
| MT5 | `ABUTRON_FP_DEMO_LOGIN`, `ABUTRON_FP_DEMO_PASSWORD`, `ABUTRON_FP_DEMO_SERVER`; optional `ABUTRON_FP_DEMO_TERMINAL_PATH` |
| cTrader | `ABUTRON_FP_DEMO_CLIENT_ID`, `ABUTRON_FP_DEMO_CLIENT_SECRET`, `ABUTRON_FP_DEMO_ACCESS_TOKEN`, `ABUTRON_FP_DEMO_ACCOUNT_ID` |

Use a distinct prefix for every account. A live read-only alias needs its own appropriately scoped credentials. Rotate credentials according to the broker/organization policy. The API exposes missing variable **names**, not their values.

For Compose, root `.env` interpolation does not automatically inject arbitrary account variables into the container. Add the selected account-prefix variables to the `api` service environment or an approved container-secret mechanism; never place them in `VITE_*` variables or the image.

## Optional runtimes

The default backend installation does not include a broker runtime.

### MetaTrader 5

Use a supported Windows host with the official MetaTrader 5 terminal and its Python integration. A Linux pip installation is not a substitute for this runtime.

```powershell
py -3.11 -m venv .venv
.venv\Scripts\pip install -r backend\requirements-mt5.txt
```

The terminal must be logged into the account/server being checked. The adapter verifies login, account trade mode, and exact configured server before returning a connected snapshot. Every order validation and submission initializes a fresh terminal session and shuts it down afterwards.

### cTrader

Install the inspected Open API client and TLS hostname-verification support on the secured API/broker host:

```bash
.venv/bin/pip install -r backend/requirements-brokers.txt
```

For a custom container image:

```bash
docker build --build-arg INSTALL_CTRADER=true -t abutron-ctrader:local .
# Or with Compose:
INSTALL_CTRADER=true docker compose build api
```

The implementation uses `demo.ctraderapi.com:5035` or `live.ctraderapi.com:5035`; users cannot supply an arbitrary host. Application authentication precedes account authentication. Provision the official Open API application credentials and account access token, and permit outbound TLS to the required environment only.

The [cTrader symbol-data documentation](https://help.ctrader.com/open-api/symbol-data/) defines trend-bar relative prices. The adapter converts `(low + deltaClose) / 100000`, rounds to the symbol's digits, and treats the latest M1 close only as an **indicative** reference—not an executable bid/ask quote.

## Enabling broker-demo submission

Keep the following defaults unless a real demo-validation session is intended:

```dotenv
BROKER_DEMO_EXECUTION_ENABLED=false
BROKER_CONNECTION_TTL_SECONDS=900
BROKER_ORDER_RECOVERY_SECONDS=120
```

For a controlled demo-validation window:

1. Install the required runtime and provision server-side credentials.
2. Set `BROKER_DEMO_EXECUTION_ENABLED=true` on the API/broker host and restart it.
3. As an admin, create a demo account alias with conservative lot, notional, and daily-attempt caps.
4. Run **Check connection**. Confirm the actual account ID/server/mode in the returned snapshot.
5. Enable demo routing on that account. A fresh successful connection is mandatory; configuration changes reset routing and connection state.
6. Validate and persist an order intent. No external order is sent at this step.
7. Review the indicative reference, notional estimate, account version, limits, and client order ID.
8. Type `SEND DEMO ORDER` and submit once.

The server opt-in and per-account routing switch are both required. Emergency halt, stale connection, changed account configuration, excessive volume/notional, or the daily attempt budget blocks submission. The atomic `validated → submitting` database claim prevents two API requests from submitting the same persisted intent concurrently.

## API workflow

All mutations require admin authorization and are workspace-scoped.

| Action | Endpoint |
|---|---|
| Runtime capabilities | `GET /api/v1/brokers/capabilities` |
| List/create accounts | `GET` / `POST /api/v1/brokers/accounts` |
| Replace account configuration and reset routing | `PUT /api/v1/brokers/accounts/{account_id}` |
| Real connection check | `POST /api/v1/brokers/accounts/{account_id}/check` |
| Enable/disable demo routing | `POST /api/v1/brokers/accounts/{account_id}/routing` |
| Persist and validate an intent | `POST /api/v1/brokers/accounts/{account_id}/orders/validate` |
| Confirm one demo submission | `POST /api/v1/brokers/orders/{order_id}/submit` |
| Reconcile by client order ID | `POST /api/v1/brokers/orders/{order_id}/reconcile` |
| List external intents/results | `GET /api/v1/brokers/orders` |

Submission requires the JSON body `{ "confirmation": "SEND DEMO ORDER" }`. It is not a signature or substitute for authentication; it is an additional explicit admin action after validation.

## Idempotency and uncertain outcomes

- Client order IDs are unique per workspace and are also sent to the broker as MT5 comments / cTrader `clientOrderId` and label.
- Reusing an ID for an unchanged intent returns the existing record. Reusing it for a different account version or payload returns `409`.
- Adapters look up an existing client order ID before submission. cTrader history pagination must complete without gaps before a new order can be sent.
- A transport timeout, missing send result, application interruption, or failed pre-send duplicate lookup is treated conservatively as `unknown` where broker acceptance cannot be ruled out.
- `unknown` and `submitting` orders cannot be retried through the submit endpoint. Reconcile by client order ID first. Startup recovery marks stale interrupted submissions `unknown`; it never resends them.
- MT5 reconciliation uses terminal order history. cTrader reconciliation searches the last 30 days. If no matching order is found, the result remains `unknown` and still must not be blindly resubmitted.
- `accepted`, `partially_filled`, and `filled` are distinct. Accepted is never reported as a fill. A later fill event for an existing cTrader order requires accumulated-volume reconciliation.

## Price, volume, and risk semantics

- MT5 validates against current tick data, symbol volume bounds/step, contract size, filling mode, and `order_check`. Its reference is side-specific bid/ask; notional is an estimate, not a guaranteed margin or account-currency conversion.
- cTrader derives integer broker volume from the returned `lotSize`, `minVolume`, `maxVolume`, and `stepVolume`; it never assumes a universal lot size. Its indicative notional is labelled in `quote` units. Configure conservative caps and perform currency-conversion review for non-matching account/quote currencies before a real demo-validation session.
- cTrader market orders use immediate-or-cancel. MT5 uses the filling mode advertised by the symbol. Neither path guarantees execution or a price.
- Broker positions, balances, and fills are **not** folded into the internal paper NAV or scenario engine. Broker order records retain their own execution/reconciliation metadata.
- There is no broker cancellation, liquidation, smart-order routing, slippage model, or best-execution claim in this phase.

## Emergency stop and incident handling

`POST /api/v1/risk/emergency-stop` disables every broker-demo routing switch in the workspace in addition to stopping internal paper automation and liquidating only internal paper positions. It does **not** cancel broker-side orders, close broker positions, or liquidate a broker account. Risk resume does not re-enable broker routing.

For an uncertain order, preserve its client order ID and audit events, inspect the broker terminal/account independently, and use the reconcile endpoint. Do not create a replacement order merely because the API timed out. Verify `/api/v1/audit/verify` after the incident.

## Validation boundary

The committed tests use fake terminals/transports and temporary databases. They cover adapter locks, account/environment verification, cTrader authentication sequencing and host selection, volume/price conversion, history pagination, duplicate prevention, two-step lifecycle, RBAC/workspace isolation, unknown outcomes, startup recovery, and emergency stop. They do not establish connectivity to FP Markets, IC Markets, MT5, or cTrader.

Before any real demo validation, run a separately reviewed integration check on the actual runtime with the smallest broker-supported order size, confirm the result directly in the broker account, and test an induced timeout/reconciliation drill. Real-money routing still requires a later explicit product/security unlock and code change.
