"""Tests for the chronological bias-free Backtesting Engine."""

from app.backtesting.engine import BacktestConfig, BacktestEngine, generate_synthetic_historical_bars
from app.core.config import FeeAndProfitSettings
from app.fees.calculator import NetProfitabilityCalculator


def test_backtester_runs_with_slippage_sensitivity_and_no_lookahead() -> None:
    fee_calc = NetProfitabilityCalculator(FeeAndProfitSettings())
    bt = BacktestEngine(fee_calc)
    bars = generate_synthetic_historical_bars(["TATASTEEL", "BEL"], bars_per_symbol=120, seed=42)
    report = bt.run(bars, BacktestConfig())

    assert "summary" in report
    assert "slippage_sensitivity" in report
    assert len(report["slippage_sensitivity"]) == 3
    assert report["execution_assumptions"]["look_ahead_bias"] is False
    assert report["execution_assumptions"]["survivorship_bias"] is False
