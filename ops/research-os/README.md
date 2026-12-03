# Research OS Phase A (FP only, research only)

Read-only scanner of the 13 Abutron V9 symbols on FP Markets, run on the V9 server.

* `backend/app/data/broker_files.py`: read-only parser for the FP EA exports (`ABUTRON_FP_QUOTES_V305`, `BARS_V305`, `BARSX_V307`). Header lines 3-5 (account identity) are skipped.
* `backend/app/data/symbol_map.py`: canonical V9 names, FP symbols (verified), IC Markets slot for `ICMarketsSC-Demo` (candidates, disabled).
* `backend/app/research_os/`: deterministic EMA20/EMA50 trend scanner and CLI. `orders_sent` is a constant 0; no broker, network or DB imports.
* `ops/research-os/`: systemd oneshot + 15-minute timer (`nice 19`, idle I/O, `CPUQuota=25%`, `PrivateNetwork=yes`, no capabilities), a root stage step that copies the 3 FP DEMO exports with identity lines blanked (refuses non-DEMO), a publish step, and a read-only web panel.

Outputs: `/var/lib/apex/operator-live/research-os.json` (full, root:apexagent 0640) and `/var/www/apex-landing/research-os/market-trend.json` (general trend only, public).

Phase A sends no orders, reads no credentials and writes no portal database. The Vercel deployment is not affected.

## IC Markets demo feed (read-only)

`mql5/AbutronBrokerNativeFeedV2_v2.03.mq5` is the per-client MT5 proof script (heartbeat unchanged) plus a
read-only `IC_MARKETS` export written after each heartbeat, bounded so it cannot delay it. It writes, to
`MQL5/Files` of the IC demo terminal: `ABUTRON_IC_SYMBOLS_V1.txt` (all symbols: name, description, path),
`ABUTRON_IC_RESOLVE_V1.txt` (which candidate name resolved for each of the 13 canonical symbols),
`ABUTRON_IC_QUOTES_V1.txt` and `ABUTRON_IC_BARS_V1.txt` (M5/M15/H1/H4, same 7-header-line layout as the FP
exports, lines 3-5 carry no account identity). No order functions. `stage-feed.sh` stages them into
`/run/abutron-research-os/ic` (tolerant of missing files); `cli.py` reads them only once the IC slot in
`symbol_map.py` is enabled with the names confirmed by `ABUTRON_IC_RESOLVE_V1.txt`, otherwise IC stays pending.

## Complete Research OS: plans, ledger, shadow scorer, comparison (read-only)

Still strictly read-only toward trading: `execution_enabled` false, `orders_sent` 0, no broker/order imports, no SQLite writes
(runner `engine.db` is opened `mode=ro`), no seats/runners/EAs touched.

* `stage_ctx.py` (root, from `stage-feed.sh`): writes sanitised `/run/abutron-research-os/ctx/{specs-fp,specs-ic,runners}.json` -
  instrument specs (FP: native cost report, all 13; IC: order-EA SPEC rows, XAUUSD+DE40, other IC symbols use the FP spec flagged
  `SPEC_PROXY_FP`), per demo runner the equity, MACROSS candidate decisions (48 h), latest decision per symbol, opened/closed trades.
* `plans.py`: per symbol and broker: direction, confidence, trend per TF, entry zone (market + 0.5 ATR pullback), stop (M15 fractal
  swing + 0.1 ATR buffer, min-stop 1 ATR M15, capped 3 ATR H1, ATR fallback), 3R target, lots at 0.5% risk per demo account (floor to
  volume step; `BELOW_MIN_LOT` flagged with the true min-lot risk %), reason codes, `STALE`/`NO_DATA` status.
* `ledger.py`: append-only `/var/lib/abutron-research-os/ledger/plans-YYYYMMDD.jsonl` (every symbol, every scan, both brokers, no
  account data), episode ids, and a closed-M5 bar archive `bars/<broker>/<SYMBOL>-M5.csv`.
* `shadow.py` (`abutron-research-os-shadow.timer`, :17/:47): scores each new actionable episode on real archived bars after the plan
  (TP / SL / 48 h expiry marked to market; SL first if both in one bar; spread on SELL), appends `outcomes.jsonl`, writes `track-record.json`.
  Win rate / R are only meaningful after 30 resolved plans per broker; the JSON says how many days that should take.
* `compare.py`: plans vs the FP/IC MACROSS runners' candidate decisions: agree / conflict / Research-neutral, runner R replayed on
  the same bars (pending BRK entries need a fill), opened/closed trade counts.
* `assemble.py`: full private report (masked runner labels) and `public_view_full` (generic labels "FP demo A", no equity, no
  accounts, no servers). The panel (`research-os-panel.js`) renders plans, data health, FP-vs-IC, track record and comparison.
