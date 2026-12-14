"""Tests for Order Execution Engine & Paper Trading Simulator."""

import pytest

from app.broker.kite_client import KiteBrokerClient
from app.core.config import Settings
from app.core.types import DepthLevel, MarketQuote, OrderSide, OrderStatus, TradingMode
from app.execution.engine import OrderExecutionEngine


@pytest.mark.asyncio
async def test_paper_execution_respects_limit_and_partial_fills() -> None:
    client = KiteBrokerClient(Settings())
    engine = OrderExecutionEngine(client)
    quote = MarketQuote(
        instrument_token=738561,
        symbol="TATASTEEL",
        ltp=150.0,
        bids=[DepthLevel(price=149.95, quantity=100)],
        asks=[
            DepthLevel(price=150.00, quantity=40),
            DepthLevel(price=150.10, quantity=100),  # Above 150.05 limit
        ],
    )
    order = await engine.execute_entry_order(
        mode=TradingMode.PAPER,
        symbol="TATASTEEL",
        instrument_token=738561,
        side=OrderSide.BUY,
        quantity=100,
        limit_price=150.05,
        quote=quote,
        signal_id="SIG-TEST-1",
    )
    assert order.status == OrderStatus.PARTIAL
    assert order.filled_quantity == 40
    assert order.average_fill_price == 150.0


@pytest.mark.asyncio
async def test_observation_mode_refuses_order_placement() -> None:
    client = KiteBrokerClient(Settings())
    engine = OrderExecutionEngine(client)
    quote = MarketQuote(instrument_token=1, symbol="BEL", ltp=250.0)
    with pytest.raises(RuntimeError):
        await engine.execute_entry_order(
            mode=TradingMode.OBSERVATION,
            symbol="BEL",
            instrument_token=1,
            side=OrderSide.BUY,
            quantity=10,
            limit_price=250.0,
            quote=quote,
        )



@pytest.mark.asyncio
async def test_passive_queue_execution_never_assumes_ltp_touch_fills() -> None:
    client = KiteBrokerClient(Settings())
    engine = OrderExecutionEngine(client, execution_timeout_sec=5.0)
    quote = MarketQuote(
        instrument_token=738561,
        symbol="TATASTEEL",
        ltp=150.00,  # LTP equals limit price at best_bid!
        bids=[DepthLevel(price=150.00, quantity=1000)],
        asks=[DepthLevel(price=150.45, quantity=1000)],
    )

    # 1. Queue ahead = 1000, observed flow = 600 -> LTP touching 150.00 must NOT fill
    unfilled = await engine.execute_entry_order(
        mode=TradingMode.PAPER,
        symbol="TATASTEEL",
        instrument_token=738561,
        side=OrderSide.BUY,
        quantity=200,
        limit_price=150.00,
        quote=quote,
        signal_id="SIG-Q1",
        passive_only=True,
        queue_ahead_qty=1000,
        execution_probability=0.70,
        observed_flow_qty=600,
    )
    assert unfilled.status == OrderStatus.TIMED_OUT
    assert unfilled.filled_quantity == 0

    # 2. Observed flow = 1150 clears queue -> partial fill scaled by execution probability
    partial = await engine.execute_entry_order(
        mode=TradingMode.PAPER,
        symbol="TATASTEEL",
        instrument_token=738561,
        side=OrderSide.BUY,
        quantity=200,
        limit_price=150.00,
        quote=quote,
        signal_id="SIG-Q2",
        passive_only=True,
        queue_ahead_qty=1000,
        execution_probability=0.60,
        observed_flow_qty=1150,
    )
    assert partial.status == OrderStatus.PARTIAL
    assert 0 < partial.filled_quantity < 200
    assert partial.average_fill_price == 150.00

    # 3. Exceeding max order wait time cancels passive order cleanly
    timed_out = await engine.execute_entry_order(
        mode=TradingMode.PAPER,
        symbol="TATASTEEL",
        instrument_token=738561,
        side=OrderSide.BUY,
        quantity=200,
        limit_price=150.00,
        quote=quote,
        signal_id="SIG-Q3",
        passive_only=True,
        queue_ahead_qty=100,
        execution_probability=0.80,
        observed_flow_qty=2000,
        wait_elapsed_sec=6.0,
        max_wait_sec=5.0,
    )
    assert timed_out.status == OrderStatus.TIMED_OUT
    assert timed_out.filled_quantity == 0
