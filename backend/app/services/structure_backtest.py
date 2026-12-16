"""Out-of-sample, cost-stressed research backtester for causal S/R channels and Order Blocks.

Execution assumptions (conservative, research-only):
- Signals are evaluated strictly at bar ``t`` close and executed at bar ``t + 1`` **open**.
- Spread (per bar ``bar.spread``, when provided) plus ``fee_bps`` and ``slippage_bps`` are
  deducted adversely on both entry and exit.
- Inside any bar where both stop-loss and take-profit are touched, **stop-loss hits first**.
- Splits series 60% Train / 20% Validation / 20% Test and re-runs the full simulation at **2× costs**.
- Never connected to broker routing or ``abutron_risk_core``.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Literal

from .structure import (
    OHLCBar,
    OrderBlockConfig,
    SRChannelConfig,
    detect_order_blocks,
    detect_sr_channels,
)

StrategyName = Literal["sr_breakout", "sr_bounce", "ob_retest", "ob_breaker"]


@dataclass(frozen=True)
class StructureBacktestConfig:
    strategy: StrategyName = "ob_retest"
    fee_bps: float = 1.0
    slippage_bps: float = 0.5
    atr_stop_mult: float = 1.5
    reward_risk: float = 2.0
    risk_per_trade_pct: float = 0.5
    max_bars_hold: int = 20
    bars_per_year: float = 252.0
    train_frac: float = 0.60
    val_frac: float = 0.20
    min_test_trades: int = 10
    min_sharpe: float = 0.8
    max_drawdown_pct: float = 12.0
    sr_config: SRChannelConfig = SRChannelConfig()
    ob_config: OrderBlockConfig = OrderBlockConfig()

    def __post_init__(self) -> None:
        if not math.isfinite(self.fee_bps) or self.fee_bps < 0:
            raise ValueError("fee_bps must be >= 0")
        if not math.isfinite(self.slippage_bps) or self.slippage_bps < 0:
            raise ValueError("slippage_bps must be >= 0")
        if not math.isfinite(self.atr_stop_mult) or self.atr_stop_mult <= 0:
            raise ValueError("atr_stop_mult must be > 0")
        if not math.isfinite(self.reward_risk) or self.reward_risk <= 0:
            raise ValueError("reward_risk must be > 0")
        if not math.isfinite(self.risk_per_trade_pct) or not (0 < self.risk_per_trade_pct <= 5.0):
            raise ValueError("risk_per_trade_pct must be in (0, 5]")
        if self.max_bars_hold < 1:
            raise ValueError("max_bars_hold must be >= 1")
        if not (0.2 <= self.train_frac <= 0.8 and 0.05 <= self.val_frac <= 0.4 and self.train_frac + self.val_frac < 0.95):
            raise ValueError("Invalid train/val split fractions")


@dataclass(frozen=True)
class TradeRecord:
    side: Literal["buy", "sell"]
    entry_bar: int
    exit_bar: int
    entry_price: float
    exit_price: float
    stop_price: float
    take_profit: float
    r_multiple: float
    equity_return: float
    exit_reason: str


def _signal_at_bar(
    bar_idx: int,
    bars: list[OHLCBar],
    strategy: StrategyName,
    sr_snaps,
    ob_snaps,
) -> tuple[Literal["buy", "sell"] | None, float | None]:
    """Return ``(side, atr)`` signal known strictly at ``bars[bar_idx]`` close."""
    bar = bars[bar_idx]
    if strategy in ("sr_breakout", "sr_bounce"):
        snap = sr_snaps[bar_idx]
        if snap.atr is None or snap.atr <= 0:
            return None, None
        if strategy == "sr_breakout":
            if snap.resistance_broken and not snap.support_broken:
                return "buy", snap.atr
            if snap.support_broken and not snap.resistance_broken:
                return "sell", snap.atr
        else:
            # Bounce: bar wick tested channel and closed back outside in the bounce direction.
            for ch in snap.channels:
                if bar.low <= ch.high and bar.close > ch.high and bar.open >= ch.low:
                    return "buy", snap.atr
                if bar.high >= ch.low and bar.close < ch.low and bar.open <= ch.high:
                    return "sell", snap.atr
        return None, snap.atr

    snap = ob_snaps[bar_idx]
    if snap.atr is None or snap.atr <= 0:
        return None, None
    if strategy == "ob_retest":
        if snap.bull_retest is not None and snap.bear_retest is None:
            return "buy", snap.atr
        if snap.bear_retest is not None and snap.bull_retest is None:
            return "sell", snap.atr
    else:
        # Breaker flip: invalidated bull OB -> sell; invalidated bear OB -> buy.
        if snap.new_bull_breaker is not None and snap.new_bear_breaker is None:
            return "sell", snap.atr
        if snap.new_bear_breaker is not None and snap.new_bull_breaker is None:
            return "buy", snap.atr
    return None, snap.atr


def _simulate_trades(
    bars: list[OHLCBar],
    cfg: StructureBacktestConfig,
    *,
    cost_mult: float = 1.0,
) -> tuple[list[TradeRecord], list[float]]:
    """Run causal simulation returning trades and per-bar equity returns."""
    sr_snaps = detect_sr_channels(bars, cfg.sr_config) if cfg.strategy.startswith("sr_") else []
    ob_snaps = detect_order_blocks(bars, cfg.ob_config) if cfg.strategy.startswith("ob_") else []

    per_side_bps = (cfg.fee_bps + cfg.slippage_bps) * cost_mult / 10_000.0
    risk_frac = cfg.risk_per_trade_pct / 100.0

    trades: list[TradeRecord] = []
    bar_returns: list[float] = [0.0] * len(bars)

    open_side: Literal["buy", "sell"] | None = None
    entry_bar = 0
    entry_price = 0.0
    stop_price = 0.0
    tp_price = 0.0
    stop_dist = 0.0
    pending_signal: tuple[Literal["buy", "sell"], float] | None = None

    for t, bar in enumerate(bars):
        # 1. Execute any signal from bar t - 1 strictly at bar t OPEN (adverse spread + slippage).
        if open_side is None and pending_signal is not None:
            side, sig_atr = pending_signal
            half_spread = 0.5 * bar.spread * cost_mult
            if side == "buy":
                fill = (bar.open + half_spread) * (1.0 + per_side_bps)
                stop_dist = sig_atr * cfg.atr_stop_mult
                stop_price = fill - stop_dist
                tp_price = fill + stop_dist * cfg.reward_risk
            else:
                fill = (bar.open - half_spread) * (1.0 - per_side_bps)
                stop_dist = sig_atr * cfg.atr_stop_mult
                stop_price = fill + stop_dist
                tp_price = fill - stop_dist * cfg.reward_risk
            if stop_dist > 0 and stop_price > 0 and tp_price > 0:
                open_side = side
                entry_bar = t
                entry_price = fill
            pending_signal = None

        # 2. Check conservative exit conditions on the active trade during bar t (SL checked before TP).
        if open_side is not None:
            half_spread = 0.5 * bar.spread * cost_mult
            raw_exit: float | None = None
            reason = ""
            if open_side == "buy":
                if bar.low <= stop_price:
                    raw_exit = (stop_price - half_spread) * (1.0 - per_side_bps)
                    reason = "stop_loss"
                elif bar.high >= tp_price:
                    raw_exit = (tp_price - half_spread) * (1.0 - per_side_bps)
                    reason = "take_profit"
            else:
                if bar.high >= stop_price:
                    raw_exit = (stop_price + half_spread) * (1.0 + per_side_bps)
                    reason = "stop_loss"
                elif bar.low <= tp_price:
                    raw_exit = (tp_price + half_spread) * (1.0 + per_side_bps)
                    reason = "take_profit"
            if raw_exit is None and (t - entry_bar + 1) >= cfg.max_bars_hold:
                if open_side == "buy":
                    raw_exit = (bar.close - half_spread) * (1.0 - per_side_bps)
                else:
                    raw_exit = (bar.close + half_spread) * (1.0 + per_side_bps)
                reason = "time_exit"

            if raw_exit is not None:
                pnl_price = (raw_exit - entry_price) if open_side == "buy" else (entry_price - raw_exit)
                r_mult = pnl_price / stop_dist if stop_dist > 0 else 0.0
                eq_ret = max(-0.99, r_mult * risk_frac)
                bar_returns[t] += eq_ret
                trades.append(
                    TradeRecord(
                        side=open_side,
                        entry_bar=entry_bar,
                        exit_bar=t,
                        entry_price=entry_price,
                        exit_price=raw_exit,
                        stop_price=stop_price,
                        take_profit=tp_price,
                        r_multiple=r_mult,
                        equity_return=eq_ret,
                        exit_reason=reason,
                    )
                )
                open_side = None

        # 3. Evaluate bar t close signal for execution at bar t + 1 open.
        if open_side is None and t < len(bars) - 1:
            side_sig, sig_atr = _signal_at_bar(t, bars, cfg.strategy, sr_snaps, ob_snaps)
            if side_sig is not None and sig_atr is not None and sig_atr > 0:
                pending_signal = (side_sig, sig_atr)

    return trades, bar_returns


def _slice_metrics(
    bar_returns: list[float],
    trades: list[TradeRecord],
    start: int,
    end: int,
    bars_per_year: float,
) -> dict:
    seg_returns = bar_returns[start:end]
    seg_trades = [tr for tr in trades if start <= tr.exit_bar < end]
    if not seg_returns:
        return {
            "bars": 0,
            "trades": 0,
            "sharpe": 0.0,
            "annualReturnPct": 0.0,
            "maxDrawdownPct": 0.0,
            "winRatePct": 0.0,
            "profitFactor": 0.0,
            "expectancyR": 0.0,
        }
    mean = sum(seg_returns) / len(seg_returns)
    variance = sum((r - mean) ** 2 for r in seg_returns) / max(1, len(seg_returns) - 1)
    std = math.sqrt(variance)
    sharpe = (mean / std) * math.sqrt(bars_per_year) if std > 0 else 0.0
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for r in seg_returns:
        equity *= 1.0 + r
        peak = max(peak, equity)
        max_dd = min(max_dd, (equity / peak - 1.0) * 100.0)
    ann_ret = (equity ** (bars_per_year / len(seg_returns)) - 1.0) * 100.0 if equity > 0 else -100.0

    gross_win = sum(tr.r_multiple for tr in seg_trades if tr.r_multiple > 0)
    gross_loss = abs(sum(tr.r_multiple for tr in seg_trades if tr.r_multiple < 0))
    win_rate = (sum(1 for tr in seg_trades if tr.r_multiple > 0) / len(seg_trades) * 100.0) if seg_trades else 0.0
    expectancy = (sum(tr.r_multiple for tr in seg_trades) / len(seg_trades)) if seg_trades else 0.0
    pf = (gross_win / gross_loss) if gross_loss > 0 else (math.inf if gross_win > 0 else 0.0)
    return {
        "bars": len(seg_returns),
        "trades": len(seg_trades),
        "sharpe": round(sharpe, 2),
        "annualReturnPct": round(ann_ret, 2),
        "maxDrawdownPct": round(max_dd, 2),
        "winRatePct": round(win_rate, 1),
        "profitFactor": round(pf, 2) if math.isfinite(pf) else "inf",
        "expectancyR": round(expectancy, 3),
    }


def run_structure_backtest(bars: list[OHLCBar], config: StructureBacktestConfig | None = None) -> dict:
    """Run an out-of-sample, 2× cost-stressed backtest on real or synthetic OHLC bars."""
    if len(bars) < 60:
        raise ValueError(f"Need at least 60 OHLC bars for train/val/test evaluation (got {len(bars)})")
    cfg = config or StructureBacktestConfig()
    trades, bar_returns = _simulate_trades(bars, cfg, cost_mult=1.0)
    stress_trades, stress_returns = _simulate_trades(bars, cfg, cost_mult=2.0)

    n = len(bars)
    train_end = int(n * cfg.train_frac)
    val_end = int(n * (cfg.train_frac + cfg.val_frac))

    train = _slice_metrics(bar_returns, trades, 0, train_end, cfg.bars_per_year)
    validation = _slice_metrics(bar_returns, trades, train_end, val_end, cfg.bars_per_year)
    test = _slice_metrics(bar_returns, trades, val_end, n, cfg.bars_per_year)
    test_stress = _slice_metrics(stress_returns, stress_trades, val_end, n, cfg.bars_per_year)

    degradation = (train["sharpe"] - test["sharpe"]) / train["sharpe"] if train["sharpe"] > 0 else 1.0
    checks = [
        {"label": f"OOS test trades >= {cfg.min_test_trades}", "passed": test["trades"] >= cfg.min_test_trades, "value": str(test["trades"])},
        {"label": f"OOS Sharpe >= {cfg.min_sharpe:.2f}", "passed": test["sharpe"] >= cfg.min_sharpe, "value": f"{test['sharpe']:.2f}"},
        {"label": f"OOS max drawdown <= {cfg.max_drawdown_pct:g}%", "passed": abs(test["maxDrawdownPct"]) <= cfg.max_drawdown_pct, "value": f"{test['maxDrawdownPct']:.2f}%"},
        {"label": "Train->test Sharpe degradation < 45%", "passed": degradation < 0.45, "value": f"{max(0.0, degradation * 100.0):.0f}%"},
        {"label": "Positive OOS return after costs", "passed": test["annualReturnPct"] > 0, "value": f"{test['annualReturnPct']:.2f}%"},
        {"label": "Positive OOS return at 2x costs", "passed": test_stress["annualReturnPct"] > 0, "value": f"{test_stress['annualReturnPct']:.2f}%"},
    ]
    return {
        "researchOnly": True,
        "warning": "RESEARCH ONLY — not connected to live broker routing or abutron_risk_core.",
        "strategy": cfg.strategy,
        "bars": n,
        "splitIndices": {"trainEnd": train_end, "valEnd": val_end},
        "config": asdict(cfg),
        "train": train,
        "validation": validation,
        "test": test,
        "testStress2x": test_stress,
        "checks": checks,
        "passed": all(ch["passed"] for ch in checks),
    }


def run_ablation(bars: list[OHLCBar], configs: list[StructureBacktestConfig]) -> list[dict]:
    """Compare multiple S/R or Order Block parameter sets on the exact same bar series."""
    return [run_structure_backtest(bars, cfg) for cfg in configs]
