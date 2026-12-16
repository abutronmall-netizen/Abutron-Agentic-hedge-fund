#!/usr/bin/env python3
"""Standalone out-of-sample research CLI for causal S/R channels and Order Blocks.

Strictly research-only: reads a historical OHLC CSV (MT5 / TradingView / generic ISO),
evaluates fixed causal detectors with 1-bar next-open execution lag and 2× cost stress,
and prints Train / Validation / Test metrics. Never connects to brokers or live routing.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.structure import OrderBlockConfig, SRChannelConfig, load_ohlc_csv  # noqa: E402
from app.services.structure_backtest import StrategyName, StructureBacktestConfig, run_ablation  # noqa: E402

_ALL_STRATEGIES: tuple[StrategyName, ...] = ("sr_breakout", "sr_bounce", "ob_retest", "ob_breaker")


def _fmt_row(label: str, m: dict) -> str:
    return (
        f"  {label:<12} bars={m['bars']:<5} trades={m['trades']:<4} "
        f"sharpe={m['sharpe']:>6.2f} ann={m['annualReturnPct']:>7.2f}% "
        f"dd={m['maxDrawdownPct']:>7.2f}% win={m['winRatePct']:>5.1f}% expR={m['expectancyR']:>6.3f}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Research-only causal S/R and Order Block CSV backtest runner.")
    parser.add_argument("--csv", type=Path, required=True, help="Historical OHLC CSV file")
    parser.add_argument("--strategy", choices=(*_ALL_STRATEGIES, "all"), default="all")
    parser.add_argument("--prd", type=int, default=10, help="S/R pivot period (default: 10)")
    parser.add_argument("--channel-atr-mult", type=float, default=0.75, help="S/R max channel width in ATR multiples")
    parser.add_argument("--swing-length", type=int, default=10, help="Order Block swing length (default: 10)")
    parser.add_argument("--max-atr-mult", type=float, default=2.0, help="Order Block max height in ATR multiples")
    parser.add_argument("--ob-end-method", choices=("wick", "close"), default="wick")
    parser.add_argument("--right-only-swings", action="store_true", help="Match Flux Charts right-only swing rule")
    parser.add_argument("--fee-bps", type=float, default=1.0, help="Per-side fee in basis points")
    parser.add_argument("--slippage-bps", type=float, default=0.5, help="Per-side slippage in basis points")
    parser.add_argument("--bars-per-year", type=float, default=252.0, help="252 for D1, 6048 for H1 FX, etc.")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON report path")
    args = parser.parse_args(argv)

    bars = load_ohlc_csv(args.csv)
    sr_cfg = SRChannelConfig(pivot_period=args.prd, channel_atr_mult=args.channel_atr_mult)
    ob_cfg = OrderBlockConfig(
        swing_length=args.swing_length,
        max_atr_mult=args.max_atr_mult,
        end_method=args.ob_end_method,
        require_left_confirmation=not args.right_only_swings,
    )
    strategies: tuple[StrategyName, ...] = _ALL_STRATEGIES if args.strategy == "all" else (args.strategy,)
    configs = [
        StructureBacktestConfig(
            strategy=strat,
            fee_bps=args.fee_bps,
            slippage_bps=args.slippage_bps,
            bars_per_year=args.bars_per_year,
            sr_config=sr_cfg,
            ob_config=ob_cfg,
        )
        for strat in strategies
    ]
    results = run_ablation(bars, configs)

    print("RESEARCH ONLY — not connected to live broker routing or abutron_risk_core.")
    print(f"Loaded {len(bars)} bars from {args.csv}")
    for res in results:
        verdict = "PASS" if res["passed"] else "FAIL"
        print(f"\n[{verdict}] strategy={res['strategy']}")
        print(_fmt_row("train", res["train"]))
        print(_fmt_row("validation", res["validation"]))
        print(_fmt_row("test", res["test"]))
        print(_fmt_row("test_2xCost", res["testStress2x"]))
        for chk in res["checks"]:
            mark = "OK" if chk["passed"] else "NO"
            print(f"    [{mark}] {chk['label']}: {chk['value']}")

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"\nWrote JSON report to {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
