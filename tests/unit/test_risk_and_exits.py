"""Unit tests for Risk Management Engine and Automatic Exit Engine."""

from datetime import datetime, timedelta, timezone

from app.core.config import ExitSettings, FeeAndProfitSettings, RiskSettings
from app.core.types import DepthLevel, ExitReason, MarketQuote, OrderSide, TradingMode, utc_now
from app.fees.calculator import NetProfitabilityCalculator
from app.portfolio.manager import IST, PortfolioAndExitManager
from app.risk.engine import RiskManagementEngine


def test_risk_blocks_live_without_kite_and_blocks_stale_data() -> None:
    risk = RiskManagementEngine(RiskSettings(market_data_stale_sec=5.0))
    res_live = risk.validate_entry(
        mode=TradingMode.LIVE,
        symbol="TATASTEEL",
        sector="METALS",
        price=150.0,
        requested_qty=50,
        open_positions_count=0,
        total_capital_deployed=0.0,
        symbol_exposure=0.0,
        sector_exposure=0.0,
        available_margin=100_000.0,
        data_age_sec=0.5,
        intraday_volatility_pct=1.2,
        kite_connected=False,
    )
    assert res_live.allowed is False

    res_stale = risk.validate_entry(
        mode=TradingMode.PAPER,
        symbol="TATASTEEL",
        sector="METALS",
        price=150.0,
        requested_qty=50,
        open_positions_count=0,
        total_capital_deployed=0.0,
        symbol_exposure=0.0,
        sector_exposure=0.0,
        available_margin=100_000.0,
        data_age_sec=9.0,
        intraday_volatility_pct=1.2,
        kite_connected=False,
    )
    assert res_stale.allowed is False


def test_consecutive_losses_auto_suspend_and_daily_loss_lockout() -> None:
    risk = RiskManagementEngine(RiskSettings(max_consecutive_losses=3, max_daily_loss=500.0))
    risk.record_trade_outcome(-100.0)
    risk.record_trade_outcome(-100.0)
    risk.record_trade_outcome(-100.0)
    res = risk.validate_entry(
        mode=TradingMode.PAPER,
        symbol="BEL",
        sector="DEFENCE",
        price=250.0,
        requested_qty=20,
        open_positions_count=0,
        total_capital_deployed=0.0,
        symbol_exposure=0.0,
        sector_exposure=0.0,
        available_margin=100_000.0,
        data_age_sec=0.2,
        intraday_volatility_pct=1.0,
        kite_connected=False,
    )
    assert res.allowed is False


def test_exit_triggers_on_liquidity_deterioration() -> None:
    fee_calc = NetProfitabilityCalculator(FeeAndProfitSettings())
    portfolio = PortfolioAndExitManager(100_000.0, ExitSettings(), fee_calc)
    portfolio.open_position(
        symbol="SAIL",
        instrument_token=4267265,
        sector="METALS",
        mode="paper",
        side=OrderSide.BUY,
        quantity=100,
        entry_price=120.0,
        stop_loss=119.5,
        target_price=121.0,
    )
    thin_quote = MarketQuote(
        instrument_token=4267265,
        symbol="SAIL",
        ltp=120.2,
        bids=[DepthLevel(price=120.15, quantity=30)],  # < 100 * 1.1
        asks=[DepthLevel(price=120.25, quantity=500)],
    )
    session_time_utc = datetime(2026, 12, 11, 10, 30, tzinfo=IST).astimezone(timezone.utc)
    portfolio._open_positions[next(iter(portfolio._open_positions))].opened_at = session_time_utc
    exits = portfolio.mark_to_market_and_check_exits(
        {"SAIL": thin_quote},
        now_utc=session_time_utc + timedelta(seconds=5),
    )
    assert len(exits) == 1
    assert exits[0][1] == ExitReason.LIQUIDITY_DETERIORATION


def test_eod_squareoff_triggers_during_closing_window() -> None:
    fee_calc = NetProfitabilityCalculator(FeeAndProfitSettings())
    portfolio = PortfolioAndExitManager(100_000.0, ExitSettings(), fee_calc)
    pos = portfolio.open_position(
        symbol="BEL",
        instrument_token=3861249,
        sector="DEFENCE",
        mode="paper",
        side=OrderSide.BUY,
        quantity=50,
        entry_price=290.0,
        stop_loss=288.0,
        target_price=293.0,
    )
    pos.opened_at = datetime(2026, 12, 11, 15, 10, tzinfo=IST).astimezone(timezone.utc)
    liquid_quote = MarketQuote(
        instrument_token=3861249,
        symbol="BEL",
        ltp=290.5,
        bids=[DepthLevel(price=290.45, quantity=500)],
        asks=[DepthLevel(price=290.55, quantity=500)],
    )
    exits = portfolio.mark_to_market_and_check_exits(
        {"BEL": liquid_quote},
        now_utc=datetime(2026, 12, 11, 15, 16, tzinfo=IST).astimezone(timezone.utc),
    )
    assert len(exits) == 1
    assert exits[0][1] == ExitReason.EOD_SQUAREOFF

    # On Saturday (weekend), paper simulator should NOT auto-close on EOD
    pos.opened_at = datetime(2026, 12, 12, 15, 15, tzinfo=IST).astimezone(timezone.utc)
    sat_exits = portfolio.mark_to_market_and_check_exits(
        {"BEL": liquid_quote},
        now_utc=datetime(2026, 12, 12, 15, 16, tzinfo=IST).astimezone(timezone.utc),
    )
    assert sat_exits == []


def test_reconfigure_capital_scales_exposure_for_large_capital() -> None:
    risk = RiskManagementEngine(RiskSettings())
    risk.reconfigure_capital(
        starting_capital=1_000_000.0,
        max_capital_deployed=800_000.0,
        max_capital_per_trade=250_000.0,
        max_concurrent_positions=5,
    )
    assert risk.settings.max_exposure_per_stock >= 250_000.0
    assert risk.settings.max_sector_exposure >= 450_000.0
    qty = risk.calculate_position_size(price=200.0, stop_loss_price=199.3)
    res = risk.validate_entry(
        mode=TradingMode.PAPER,
        symbol="TATASTEEL",
        sector="METALS",
        price=200.0,
        requested_qty=qty,
        open_positions_count=0,
        total_capital_deployed=0.0,
        symbol_exposure=0.0,
        sector_exposure=0.0,
        available_margin=1_000_000.0,
        data_age_sec=0.1,
        intraday_volatility_pct=1.0,
        kite_connected=False,
    )
    assert res.allowed is True
    assert res.approved_quantity * 200.0 > 150_000.0


def test_max_holding_duration_protects_profitable_trade_and_exits_flat_trade() -> None:
    fee_calc = NetProfitabilityCalculator(FeeAndProfitSettings())
    portfolio = PortfolioAndExitManager(100_000.0, ExitSettings(max_holding_duration_sec=900), fee_calc)
    session_t = datetime(2026, 12, 14, 11, 0, tzinfo=IST).astimezone(timezone.utc)

    win_pos = portfolio.open_position(
        symbol="BEL",
        instrument_token=3861249,
        sector="DEFENCE",
        mode="paper",
        side=OrderSide.BUY,
        quantity=60,
        entry_price=300.0,
        stop_loss=298.95,
        target_price=301.35,
    )
    win_pos.opened_at = session_t
    # Profitable at 905s (< 1.5x 900s = 1350s) -> tighten trailing stop, do NOT prematurely exit
    win_quote = MarketQuote(
        instrument_token=3861249,
        symbol="BEL",
        ltp=300.8,
        bids=[DepthLevel(price=300.75, quantity=5000)],
        asks=[DepthLevel(price=300.80, quantity=5000)],
    )
    exits_at_905 = portfolio.mark_to_market_and_check_exits({"BEL": win_quote}, now_utc=session_t + timedelta(seconds=905))
    assert exits_at_905 == []
    assert win_pos.trailing_stop > win_pos.entry_price

    # Flat/losing trade at 905s -> exit immediately via MAX_HOLDING_DURATION
    flat_quote = MarketQuote(
        instrument_token=3861249,
        symbol="BEL",
        ltp=300.0,
        bids=[DepthLevel(price=299.95, quantity=5000)],
        asks=[DepthLevel(price=300.00, quantity=5000)],
    )
    exits_flat = portfolio.mark_to_market_and_check_exits({"BEL": flat_quote}, now_utc=session_t + timedelta(seconds=905))
    assert len(exits_flat) == 1
    assert exits_flat[0][1] == ExitReason.MAX_HOLDING_DURATION


def test_breakeven_trailing_lock_activates_above_net_profit() -> None:
    fee_calc = NetProfitabilityCalculator(FeeAndProfitSettings())
    portfolio = PortfolioAndExitManager(100_000.0, ExitSettings(), fee_calc)
    pos = portfolio.open_position(
        symbol="BEL",
        instrument_token=3861249,
        sector="DEFENCE",
        mode="paper",
        side=OrderSide.BUY,
        quantity=65,
        entry_price=300.0,
        stop_loss=299.34,
        target_price=300.84,
    )
    # Move +₹0.60 (+₹39 gross, ~+₹18 net >= ₹12) -> trailing stop snaps strictly above entry + round-trip fees
    q_up = MarketQuote(
        instrument_token=3861249,
        symbol="BEL",
        ltp=300.65,
        bids=[DepthLevel(price=300.60, quantity=5000)],
        asks=[DepthLevel(price=300.65, quantity=5000)],
    )
    portfolio.mark_to_market_and_check_exits({"BEL": q_up})
    assert pos.estimated_net_pnl >= 12.0
    assert pos.trailing_stop > pos.entry_price + 0.30


def test_no_forced_loss_exit_on_liquidity_dip_when_disabled_or_l1_feed() -> None:
    fee_calc = NetProfitabilityCalculator(FeeAndProfitSettings())
    session_t = datetime(2026, 12, 14, 11, 30, tzinfo=IST).astimezone(timezone.utc)

    # 1. With exit_on_liquidity_deterioration=False (runtime default), depth dip does NOT dump at a loss
    portfolio = PortfolioAndExitManager(
        10_000_000.0,
        ExitSettings(exit_on_liquidity_deterioration=False),
        fee_calc,
    )
    pos = portfolio.open_position(
        symbol="CGCL",
        instrument_token=738561,
        sector="FINANCIALS",
        mode="paper",
        side=OrderSide.BUY,
        quantity=7000,
        entry_price=251.30,
        stop_loss=250.50,
        target_price=252.10,
    )
    pos.opened_at = session_t
    dipped_quote = MarketQuote(
        instrument_token=738561,
        symbol="CGCL",
        ltp=251.00,
        bids=[DepthLevel(price=250.95, quantity=2000)],
        asks=[DepthLevel(price=251.00, quantity=2000)],
        has_l2_depth=True,
    )
    exits = portfolio.mark_to_market_and_check_exits(
        {"CGCL": dipped_quote},
        max_loss_per_trade=12_000.0,
        now_utc=session_t + timedelta(seconds=30),
    )
    assert exits == []

    # 2. Even if exit_on_liquidity_deterioration=True, L1 public feed (has_l2_depth=False) ignores depth dips
    portfolio_l1 = PortfolioAndExitManager(
        10_000_000.0,
        ExitSettings(exit_on_liquidity_deterioration=True),
        fee_calc,
    )
    pos_l1 = portfolio_l1.open_position(
        symbol="CGCL",
        instrument_token=738561,
        sector="FINANCIALS",
        mode="paper",
        side=OrderSide.BUY,
        quantity=7000,
        entry_price=251.30,
        stop_loss=250.50,
        target_price=252.10,
    )
    pos_l1.opened_at = session_t
    dipped_l1_quote = MarketQuote(
        instrument_token=738561,
        symbol="CGCL",
        ltp=251.00,
        bids=[DepthLevel(price=250.95, quantity=2000)],
        asks=[DepthLevel(price=251.00, quantity=2000)],
        has_l2_depth=False,
    )
    exits_l1 = portfolio_l1.mark_to_market_and_check_exits(
        {"CGCL": dipped_l1_quote},
        max_loss_per_trade=12_000.0,
        now_utc=session_t + timedelta(seconds=30),
    )
    assert exits_l1 == []



def test_spread_capture_inventory_exits_on_max_inventory_holding_time() -> None:
    fee_calc = NetProfitabilityCalculator(FeeAndProfitSettings(min_net_profit_inr=20.0, min_net_return_pct=0.05))
    portfolio = PortfolioAndExitManager(
        100_000.0,
        ExitSettings(max_inventory_holding_sec=60, max_holding_duration_sec=3600),
        fee_calc,
    )
    t0 = utc_now()
    pos = portfolio.open_position(
        symbol="BANKBARODA",
        instrument_token=1,
        sector="BANKING",
        mode="paper",
        side=OrderSide.BUY,
        quantity=300,
        entry_price=250.00,
        stop_loss=249.10,
        target_price=250.70,
        is_spread_capture=True,
    )
    pos.opened_at = t0
    mid_q = MarketQuote(
        instrument_token=1,
        symbol="BANKBARODA",
        ltp=250.10,
        bids=[DepthLevel(price=250.05, quantity=1000)],
        asks=[DepthLevel(price=250.65, quantity=1000)],
    )
    # Before max_inventory_holding_sec, stay open
    assert (
        portfolio.mark_to_market_and_check_exits(
            {"BANKBARODA": mid_q},
            now_utc=t0 + timedelta(seconds=30),
        )
        == []
    )
    # At >= max_inventory_holding_sec (60s), exit at executable opposite side (best_bid=250.05) instead of waiting 3600s
    exits = portfolio.mark_to_market_and_check_exits(
        {"BANKBARODA": mid_q},
        now_utc=t0 + timedelta(seconds=65),
    )
    assert len(exits) == 1
    assert exits[0][1] == ExitReason.MAX_HOLDING_DURATION
    assert exits[0][2] == 250.05
