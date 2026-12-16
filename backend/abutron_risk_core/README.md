# abutron-risk-core

Standalone, zero-DB, zero-network, fail-closed FX/CFD risk governor and Ed25519 manifest verifier shared between the Abutron control plane (`Abutron-Agentic-hedge-fund`) and execution runners (`abutron-fx-system`).

## Guarantees
- **Asymmetric signing:** Ed25519 signature over canonical UTF-8 JSON bytes (`sort_keys=True`, `allow_nan=False`), plus `issued_at`/`expires_at` and monotonic `policy_seq` anti-rollback.
- **No override backdoors:** `fail_closed` is locked `True` and `allow_minlot_floor_override` is locked `False`. Minimum-lot trades above the risk cap return `ERR_MIN_LOT_EXCEEDS_RISK_CAP`.
- **Sequential checks (0–9):**
  0. Kill switch / emergency stop (`ERR_KILL_SWITCH_ACTIVE`)
  1. Policy Ed25519 signature, expiry, anti-rollback
  2. Live lock (`allow_live=False` default), account match, manifest scope
  3. Market hours (`ERR_MARKET_CLOSED`), required inputs, quote/vol/account/FX freshness
  4. News blackout tri-state (`None` fails closed) and spread-to-stop ratio
  5. Per-trade buffered USD stop risk (no min-lot floor override)
  6. Aggregate open + pending + in-flight stop risk across **all magics**, open position count, daily orders
  7. Volatility-scaled notional using dimensionless `p90(daily True Range / close)`
  8. Gross **and** net currency/cluster leg caps (vol-weighted % of equity)
  9. Cash-flow-adjusted daily loss and drawdown circuit breakers

## Install into an external runner environment
```bash
pip install ./backend/abutron_risk_core
```

## Shadow-mode usage
Run `evaluate_order_intent(...)` and log `verdict.model_dump(mode="json")` alongside existing runner decisions before switching enforcement on.
