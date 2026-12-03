# Research OS Phase A (FP only, research only)

Read-only scanner of the 13 Abutron V9 symbols on FP Markets, run on the V9 server.

* `backend/app/data/broker_files.py`: read-only parser for the FP EA exports (`ABUTRON_FP_QUOTES_V305`, `BARS_V305`, `BARSX_V307`). Header lines 3-5 (account identity) are skipped.
* `backend/app/data/symbol_map.py`: canonical V9 names, FP symbols (verified), IC Markets slot for `ICMarketsSC-Demo` (candidates, disabled).
* `backend/app/research_os/`: deterministic EMA20/EMA50 trend scanner and CLI. `orders_sent` is a constant 0; no broker, network or DB imports.
* `ops/research-os/`: systemd oneshot + 15-minute timer (`nice 19`, idle I/O, `CPUQuota=25%`, `PrivateNetwork=yes`, no capabilities), a root stage step that copies the 3 FP DEMO exports with identity lines blanked (refuses non-DEMO), a publish step, and a read-only web panel.

Outputs: `/var/lib/apex/operator-live/research-os.json` (full, root:apexagent 0640) and `/var/www/apex-landing/research-os/market-trend.json` (general trend only, public).

Phase A sends no orders, reads no credentials and writes no portal database. The Vercel deployment is not affected.
