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
