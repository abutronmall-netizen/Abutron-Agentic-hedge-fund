#!/usr/bin/env python3
"""Standalone CLI for the hardened M15/H1/H4 S/R Rejection Gate (12 symbols, research-only).

Runs rolling walk-forward evaluation across CSV files named ``<SYMBOL>.csv`` inside ``--csv-dir``
(or a single ``--symbol`` + ``--csv`` pair), compares ``single_3r``, ``partial_be_r``, and
(for FX majors only) ``partial_50_100_pips`` side-by-side, tracks concurrent correlated exposure,
and reports the exact deployment gate (``trades >= 30``, ``PF > 1.2``, ``2x-cost total R > 0``).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.sr_gate_backtest import (  # noqa: E402
    RESEARCH_SYMBOLS,
    ExitModel,
    SRGateConfig,
    compute_concurrent_exposure,
    run_sr_gate_symbol,
)
from app.services.structure import load_ohlc_csv  # noqa: E402

_ALL_EXITS: tuple[ExitModel, ...] = ("single_3r", "partial_be_r", "partial_50_100_pips")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hardened 12-symbol M15/H1/H4 S/R Rejection Gate research CLI.")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--csv-dir", type=Path, help="Directory holding <SYMBOL>.csv M15 Bid OHLC files")
    src.add_argument("--csv", type=Path, help="Single symbol M15 Bid OHLC CSV (requires --symbol)")
    parser.add_argument("--symbol", type=str, default=None, help="Symbol name when using --csv")
    parser.add_argument("--exit-model", choices=(*_ALL_EXITS, "all"), default="all")
    parser.add_argument("--slope-threshold", type=float, default=0.05)
    parser.add_argument("--min-stop-atr-mult", type=float, default=1.0)
    parser.add_argument("--commission-bps", type=float, default=0.35, help="Per-side commission in bps")
    parser.add_argument("--wf-folds", type=int, default=3)
    parser.add_argument("--enforce-session-filter", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    targets: list[tuple[str, Path]] = []
    if args.csv:
        if not args.symbol:
            raise SystemExit("--symbol is required when using --csv")
        targets.append((args.symbol.strip().upper(), args.csv))
    else:
        for sym in RESEARCH_SYMBOLS:
            cand = args.csv_dir / f"{sym}.csv"
            if cand.is_file():
                targets.append((sym, cand))
        if not targets:
            raise SystemExit(f"No <SYMBOL>.csv files found in {args.csv_dir} for the 12 symbols")

    exits: tuple[ExitModel, ...] = _ALL_EXITS if args.exit_model == "all" else (args.exit_model,)
    print("RESEARCH ONLY — not connected to live broker routing or abutron_risk_core.")
    payload: dict = {"researchOnly": True, "exitModels": {}}

    for exit_model in exits:
        cfg = SRGateConfig(
            exit_model=exit_model,
            slope_threshold=args.slope_threshold,
            min_stop_atr_mult=args.min_stop_atr_mult,
            commission_bps_per_side=args.commission_bps,
            wf_folds=args.wf_folds,
            enforce_session_filter=args.enforce_session_filter,
        )
        print(f"\n=== Exit model: {exit_model} ===")
        trades_by_symbol = {}
        rows = []
        for sym, path in targets:
            bars = load_ohlc_csv(path)
            res = run_sr_gate_symbol(sym, bars, cfg)
            oos_trades = res.pop("oosTrades1x", [])
            if not res.get("skipped"):
                trades_by_symbol[sym] = oos_trades
                m1 = res["oos1x"]
                m2 = res["oos2x"]
                verdict = "PASS" if res["passed"] else "FAIL"
                warn = " [SHORT_HIST]" if res["shortHistoryWarning"] else ""
                print(
                    f"  [{verdict}] {sym:<7} trades={m1['trades']:<4} PF={str(m1['profitFactor']):>5} "
                    f"R={m1['totalR']:>7.3f} R_2x={m2['totalR']:>7.3f} ddR={m1['maxDrawdownR']:>7.3f}{warn}"
                )
            else:
                print(f"  [SKIP] {sym:<7} {res['reason']}")
            rows.append(res)
        exposure = compute_concurrent_exposure(trades_by_symbol)
        print(
            f"  Concurrent exposure: max_total={exposure['maxConcurrentPositions']} "
            f"max_fx_usd={exposure['maxConcurrentFxUsdGroup']}"
        )
        payload["exitModels"][exit_model] = {"symbols": rows, "concurrentExposure": exposure}

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nWrote JSON report to {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
