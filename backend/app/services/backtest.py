from __future__ import annotations

import math
import random
from datetime import date, timedelta
from uuid import uuid4

from sqlalchemy.orm import Session

from ..audit import append_audit
from ..models import BacktestRecord, RiskPolicy
from ..schemas import BacktestCreate


def _metrics(returns: list[float], positions: list[int]) -> dict:
    if not returns:
        return {"sharpe": 0, "annualReturn": 0, "maxDrawdown": 0, "trades": 0, "winRate": 0}
    average = sum(returns) / len(returns)
    variance = sum((value - average) ** 2 for value in returns) / max(1, len(returns) - 1)
    std = math.sqrt(variance)
    equity = peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        equity *= 1 + value
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, (equity / peak - 1) * 100)
    active = [value for index, value in enumerate(returns) if positions[index] != 0]
    return {
        "sharpe": round(average / std * math.sqrt(252), 2) if std else 0,
        "annualReturn": round((equity ** (252 / len(returns)) - 1) * 100, 1),
        "maxDrawdown": round(max_drawdown, 1),
        "trades": sum(1 for index in range(1, len(positions)) if positions[index] != positions[index - 1]),
        "winRate": round(sum(1 for value in active if value > 0) / len(active) * 100, 1) if active else 0,
    }


def run_backtest(config: BacktestCreate, policy: RiskPolicy | None = None) -> dict:
    rng = random.Random(config.seed)
    length = 504
    closes = [100.0]
    market_returns: list[float] = []
    for index in range(1, length):
        regime = math.sin(index / 47) * 0.00045 + math.sin(index / 113) * 0.0003
        shock = rng.gauss(0, 1) * (0.0065 + 0.0025 * (0.5 + 0.5 * math.sin(index / 71)))
        daily_return = 0.00025 + regime + shock
        market_returns.append(daily_return)
        closes.append(closes[-1] * (1 + daily_return))
    raw_positions: list[int] = []
    for index in range(length):
        if index < config.lookback + 1:
            raw_positions.append(0)
            continue
        window = closes[index - config.lookback:index]
        average = sum(window) / len(window)
        momentum = closes[index - 1] / window[0] - 1
        std = math.sqrt(sum((value - average) ** 2 for value in window) / len(window))
        z_score = (closes[index - 1] - average) / std if std else 0
        if config.family == "Momentum":
            position = int(momentum > config.threshold / 100)
        elif config.family == "Mean reversion":
            position = int(z_score < -config.threshold / 10)
        else:
            previous_range = max(window) - min(window)
            position = int(closes[index - 1] > average + previous_range * config.threshold / 100)
        raw_positions.append(position)
    positions = [0] + raw_positions[:-1]
    net_returns = []
    for index, market_return in enumerate(market_returns, start=1):
        turnover = abs(positions[index] - positions[index - 1])
        net_returns.append(positions[index] * market_return - turnover * config.fee_bps / 10000)
    train_end, validation_end = 302, 403

    def segment(start: int, end: int) -> dict:
        return _metrics(net_returns[start:end], positions[start + 1:end + 1])

    train, validation, test = segment(0, train_end), segment(train_end, validation_end), segment(validation_end, len(net_returns))
    degradation = (train["sharpe"] - test["sharpe"]) / train["sharpe"] if train["sharpe"] > 0 else 1
    min_sharpe = policy.min_sharpe if policy else 0.8
    max_drawdown = policy.max_drawdown if policy else 12
    checks = [
        {"label": f"Out-of-sample Sharpe ≥ {min_sharpe:.2f}", "passed": test["sharpe"] >= min_sharpe, "value": f"{test['sharpe']:.2f}"},
        {"label": f"Max drawdown within {max_drawdown:g}%", "passed": abs(test["maxDrawdown"]) <= max_drawdown, "value": f"{test['maxDrawdown']:.1f}%"},
        {"label": "Validation degradation below 45%", "passed": degradation < 0.45, "value": f"{max(0, degradation * 100):.0f}%"},
        {"label": "Positive return after costs", "passed": test["annualReturn"] > 0, "value": f"{test['annualReturn']:.1f}%"},
    ]
    if policy and policy.cost_stress:
        stressed = run_backtest(config.model_copy(update={"fee_bps": config.fee_bps * 2}), policy=None)
        checks.append({"label": "Positive unseen return at 2× turnover cost", "passed": stressed["test"]["annualReturn"] > 0, "value": f"{stressed['test']['annualReturn']:.1f}%"})
    dates: list[date] = []
    cursor = date(2024, 12, 2)
    while len(dates) < length:
        if cursor.weekday() < 5:
            dates.append(cursor)
        cursor += timedelta(days=1)
    strategy_equity = benchmark_equity = 100.0
    equity_curve = [{"index": 0, "date": dates[0].isoformat(), "strategy": 100, "benchmark": 100, "phase": "Train"}]
    for index, value in enumerate(net_returns):
        strategy_equity *= 1 + value
        benchmark_equity *= 1 + market_returns[index]
        if index % 4 == 0 or index == len(net_returns) - 1:
            equity_curve.append({"index": index + 1, "date": dates[index + 1].isoformat(), "strategy": round(strategy_equity, 2), "benchmark": round(benchmark_equity, 2), "phase": "Train" if index < train_end else "Validation" if index < validation_end else "Test"})
    return {
        "config": {"name": config.name, "family": config.family, "lookback": config.lookback, "threshold": config.threshold, "feeBps": config.fee_bps, "seed": config.seed},
        "train": train, "validation": validation, "test": test, "equity": equity_curve,
        "passed": all(check["passed"] for check in checks), "checks": checks,
        "methodology": {"sessions": length, "split": [60, 20, 20], "signal_lag_sessions": 1, "synthetic": True},
    }


def save_backtest(db: Session, config: BacktestCreate, actor: str, workspace: str = "alpha-lab") -> BacktestRecord:
    result = run_backtest(config, db.get(RiskPolicy, workspace))
    record = BacktestRecord(id=f"bt_{uuid4().hex[:16]}", workspace=workspace, name=config.name, config=config.model_dump(), result=result)
    db.add(record)
    append_audit(db, "backtest.completed", actor, record.id, {"passed": result["passed"], "seed": config.seed, "synthetic": True})
    db.commit()
    return record
