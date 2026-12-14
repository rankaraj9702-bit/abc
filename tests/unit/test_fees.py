"""Unit tests for Zerodha fee schedules and pre-trade net profitability gate."""

from app.core.config import FeeAndProfitSettings
from app.core.types import DepthLevel, MarketQuote, OrderSide, ProductType
from app.fees.calculator import NetProfitabilityCalculator


def test_zerodha_intraday_charges_accuracy() -> None:
    calc = NetProfitabilityCalculator(FeeAndProfitSettings())
    charges = calc.calculate_order_charges(
        buy_value=20_000.0,
        sell_value=20_100.0,
        product=ProductType.MIS,
    )
    # Buy brok = 6.0, Sell brok = 6.03 => 12.03
    assert charges["brokerage"] == 12.03
    # STT = 0.025% of sell_value (20100 * 0.00025 = 5.025)
    assert charges["stt"] == 5.025
    # Stamp duty = 0.003% of buy_value (20000 * 0.00003 = 0.60)
    assert charges["stamp_duty"] == 0.6
    # DP must be 0 for MIS intraday
    assert charges["dp_charges"] == 0.0
    assert charges["total"] > 18.0


def test_cnc_delivery_applies_dp_charge_on_sell() -> None:
    calc = NetProfitabilityCalculator(FeeAndProfitSettings())
    charges = calc.calculate_order_charges(
        buy_value=10_000.0,
        sell_value=10_500.0,
        product=ProductType.CNC,
    )
    assert charges["brokerage"] == 0.0
    assert charges["dp_charges"] == 15.34


def test_rejects_trade_with_insufficient_net_profit() -> None:
    calc = NetProfitabilityCalculator(FeeAndProfitSettings(min_net_profit_inr=25.0))
    quote = MarketQuote(
        instrument_token=738561,
        symbol="TATASTEEL",
        ltp=150.0,
        bids=[DepthLevel(price=149.95, quantity=5000)],
        asks=[DepthLevel(price=150.00, quantity=5000)],
    )
    # Gross profit = 0.10 * 100 = ₹10.00, which cannot cover ₹20+ charges + spread + safety margin
    res = calc.evaluate_trade(
        symbol="TATASTEEL",
        side=OrderSide.BUY,
        quantity=100,
        expected_entry_price=150.00,
        expected_exit_price=150.10,
        quote=quote,
    )
    assert res.eligible is False
    assert res.estimated_net_profit < 0
    assert any("net profit" in r.lower() for r in res.rejection_reasons)


def test_rejects_trade_with_insufficient_order_book_depth() -> None:
    calc = NetProfitabilityCalculator(FeeAndProfitSettings())
    shallow_quote = MarketQuote(
        instrument_token=999001,
        symbol="ILLIQUID",
        ltp=100.0,
        bids=[DepthLevel(price=99.90, quantity=20)],
        asks=[DepthLevel(price=100.00, quantity=20)],
    )
    res = calc.evaluate_trade(
        symbol="ILLIQUID",
        side=OrderSide.BUY,
        quantity=150,
        expected_entry_price=100.00,
        expected_exit_price=101.00,
        quote=shallow_quote,
    )
    assert res.eligible is False
    assert any("depth" in r.lower() for r in res.rejection_reasons)


def test_post_tax_actual_profit_deducts_charges_and_20pct_stcg() -> None:
    from app.core.config import ExitSettings
    from app.core.types import ExitReason
    from app.portfolio.manager import PortfolioAndExitManager

    calc = NetProfitabilityCalculator(FeeAndProfitSettings(stcg_tax_rate_pct=20.0))
    portfolio = PortfolioAndExitManager(50_000.0, ExitSettings(), calc)
    pos = portfolio.open_position(
        symbol="TATASTEEL",
        instrument_token=738561,
        sector="METALS",
        mode="paper",
        side=OrderSide.BUY,
        quantity=100,
        entry_price=150.0,
        stop_loss=149.0,
        target_price=152.0,
    )
    portfolio.close_position(pos.position_id, 152.0, ExitReason.NET_PROFIT_TARGET)
    summary = portfolio.analytics_summary()
    assert summary["total_gross_pnl"] == 200.0
    assert summary["total_brokerage_and_taxes"] > 0
    assert summary["estimated_stcg_tax"] == round(summary["realized_net_pnl"] * 0.20, 2)
    assert summary["actual_post_tax_profit"] == round(
        summary["total_gross_pnl"] - summary["total_brokerage_and_taxes"] - summary["estimated_stcg_tax"],
        2,
    )


def test_cap_quantity_to_liquidity_prevents_200pct_slippage_rejection() -> None:
    calc = NetProfitabilityCalculator(FeeAndProfitSettings())
    quote = MarketQuote(
        instrument_token=738561,
        symbol="ANGELONE",
        ltp=408.70,
        bids=[
            DepthLevel(price=408.65, quantity=2500),
            DepthLevel(price=408.60, quantity=3000),
            DepthLevel(price=408.55, quantity=3500),
        ],
        asks=[
            DepthLevel(price=408.70, quantity=2500),
            DepthLevel(price=408.75, quantity=3000),
            DepthLevel(price=408.80, quantity=3500),
        ],
    )
    # Huge desired qty (₹80L / 408.70 ≈ 19,574 shares) exceeds total book depth (9,000) -> clamp safely
    capped = calc.cap_quantity_to_liquidity(quote, OrderSide.BUY, 19_574)
    assert 2_000 <= capped <= 6_300
    eval_res = calc.evaluate_trade(
        symbol="ANGELONE",
        side=OrderSide.BUY,
        quantity=capped,
        expected_entry_price=408.70,
        expected_exit_price=round(408.70 * 1.0028, 2),
        quote=quote,
    )
    assert eval_res.eligible is True
    assert eval_res.estimated_net_profit > 1000.0
