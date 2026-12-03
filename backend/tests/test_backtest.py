from __future__ import annotations

from app.schemas import BacktestCreate
from app.services.backtest import run_backtest


def test_backtest_costs_and_windows():
    base = BacktestCreate(name="Test", family="Momentum", fee_bps=0)
    costly = BacktestCreate(name="Test", family="Momentum", fee_bps=50)
    free_result = run_backtest(base)
    costly_result = run_backtest(costly)
    assert costly_result["test"]["annualReturn"] < free_result["test"]["annualReturn"]
    assert free_result["equity"][0]["phase"] == "Train"
    assert free_result["equity"][-1]["phase"] == "Test"
    assert any(point["phase"] == "Validation" for point in free_result["equity"])


def test_backtest_seed_is_reproducible():
    first = run_backtest(BacktestCreate(name="A", seed=7))
    second = run_backtest(BacktestCreate(name="A", seed=7))
    assert first == second
