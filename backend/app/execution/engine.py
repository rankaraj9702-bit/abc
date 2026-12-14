"""Idempotent Order Execution Engine & Realistic Paper Trading Simulator."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from app.broker.kite_client import KiteBrokerClient
from app.core.logging import get_logger
from app.core.types import (
    DepthLevel,
    MarketQuote,
    OrderSide,
    OrderStatus,
    OrderType,
    ProductType,
    TradingMode,
    utc_now,
)

logger = get_logger(__name__)


@dataclass
class OrderRecord:
    client_order_id: str
    broker_order_id: Optional[str]
    signal_id: Optional[str]
    mode: TradingMode
    symbol: str
    instrument_token: int
    side: OrderSide
    order_type: OrderType
    product: ProductType
    quantity: int
    limit_price: float
    filled_quantity: int = 0
    average_fill_price: float = 0.0
    slippage_inr: float = 0.0
    status: OrderStatus = OrderStatus.PENDING
    status_message: str = ""
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)


class OrderExecutionEngine:
    """Handles idempotent order routing for PAPER and LIVE modes with timeout, partial fill, and reconciliation."""

    def __init__(
        self,
        kite_client: KiteBrokerClient,
        execution_timeout_sec: float = 8.0,
    ) -> None:
        self._kite = kite_client
        self._timeout_sec = execution_timeout_sec
        self._orders: dict[str, OrderRecord] = {}
        self._active_signal_ids: set[str] = set()
        self._pending_symbols: set[str] = set()

    @property
    def orders(self) -> list[OrderRecord]:
        return list(self._orders.values())

    def has_pending_or_duplicate(self, symbol: str, signal_id: str | None) -> bool:
        if signal_id and signal_id in self._active_signal_ids:
            return True
        if symbol in self._pending_symbols:
            return True
        return False

    @staticmethod
    def _simulate_book_fill(
        levels: list[DepthLevel], quantity: int, limit_price: float, side: OrderSide
    ) -> tuple[int, float, float]:
        """Simulate realistic partial/full fill across L5 depth respecting limit price."""
        if not levels or quantity <= 0:
            return 0, 0.0, 0.0

        filled = 0
        total_notional = 0.0
        for lvl in levels:
            # Limit price constraint
            if side == OrderSide.BUY and lvl.price > limit_price:
                break
            if side == OrderSide.SELL and lvl.price < limit_price:
                break
            take = min(quantity - filled, lvl.quantity)
            if take <= 0:
                continue
            filled += take
            total_notional += take * lvl.price
            if filled >= quantity:
                break

        if filled == 0:
            return 0, 0.0, 0.0

        avg_px = round(total_notional / filled, 4)
        slippage = round(
            max(0.0, avg_px - limit_price) * filled
            if side == OrderSide.BUY
            else max(0.0, limit_price - avg_px) * filled,
            4,
        )
        return filled, avg_px, slippage

    @staticmethod
    def simulate_passive_limit_fill(
        *,
        quote: MarketQuote,
        quantity: int,
        limit_price: float,
        side: OrderSide,
        queue_ahead_qty: int = 0,
        execution_probability: float = 0.5,
        observed_flow_qty: int | None = None,
        wait_elapsed_sec: float = 0.0,
        max_wait_sec: float = 8.0,
    ) -> tuple[int, float, float, str]:
        """Simulate queue-aware passive limit fill without crossing opposite BBO.

        Never assumes LTP touching limit_price implies execution: requires opposite-side
        trade flow to clear `queue_ahead_qty` within `max_wait_sec`.
        """
        if quantity <= 0 or quote.best_bid <= 0 or quote.best_ask <= quote.best_bid:
            return 0, 0.0, 0.0, "Passive order cancelled: invalid two-sided BBO"

        if wait_elapsed_sec > max_wait_sec:
            return 0, 0.0, 0.0, f"Passive order timed out after {wait_elapsed_sec:.1f}s > {max_wait_sec:.1f}s"

        # Enforce passive non-crossing rule
        if side == OrderSide.BUY and limit_price >= quote.best_ask:
            return 0, 0.0, 0.0, "Passive BUY limit rejected: would cross best_ask"
        if side == OrderSide.SELL and limit_price <= quote.best_bid:
            return 0, 0.0, 0.0, "Passive SELL limit rejected: would cross best_bid"

        # If spread collapsed below 2 ticks while resting, abort passive fill
        if quote.spread < 0.05:
            return 0, 0.0, 0.0, "Passive order cancelled: zero spread"

        effective_queue = max(0, queue_ahead_qty)
        p_fill = max(0.0, min(1.0, execution_probability))
        if p_fill < 0.20:
            return 0, 0.0, 0.0, f"Passive fill skipped: low execution probability ({p_fill:.2f})"

        touched = (side == OrderSide.BUY and quote.ltp <= limit_price) or (
            side == OrderSide.SELL and quote.ltp >= limit_price
        )
        stepped_inside = (side == OrderSide.BUY and limit_price > quote.best_bid) or (
            side == OrderSide.SELL and limit_price < quote.best_ask
        )

        if observed_flow_qty is not None:
            # Explicit flow observation: LTP touch alone NEVER fills unless flow clears queue_ahead
            if observed_flow_qty <= effective_queue:
                return (
                    0,
                    0.0,
                    0.0,
                    f"Resting at queue position {effective_queue} (flow {observed_flow_qty} insufficient despite LTP={quote.ltp})",
                )
            clearable = observed_flow_qty - effective_queue
            if not touched and not stepped_inside:
                return 0, 0.0, 0.0, "Market has not traded down/up to passive limit price"
            fill_qty = min(quantity, max(0, int(round(clearable * p_fill))))
        else:
            # Single-snapshot estimation (used inside step_cycle when tick delta isn't streamed externally)
            opposite_qty = quote.best_ask_qty if side == OrderSide.BUY else quote.best_bid_qty
            est_flow = int(opposite_qty * (1.25 if stepped_inside else 1.0) * p_fill)
            if not touched and not stepped_inside:
                return 0, 0.0, 0.0, "Resting limit awaiting opposite flow without crossing spread"
            if stepped_inside:
                fill_qty = min(quantity, max(0, int(min(opposite_qty, est_flow) * p_fill)))
            else:
                # At BBO: require queue clearance
                clearable = est_flow - int(effective_queue * 0.5)
                if clearable <= 0:
                    return 0, 0.0, 0.0, f"Unfilled at BBO queue (ahead={effective_queue}, p={p_fill:.2f})"
                fill_qty = min(quantity, clearable)

        if fill_qty <= 0:
            return 0, 0.0, 0.0, "Passive queue not cleared within cycle"

        return fill_qty, round(limit_price, 4), 0.0, f"Passive queue cleared {fill_qty}/{quantity} @ ₹{limit_price:.2f}"

    async def execute_entry_order(
        self,
        *,
        mode: TradingMode,
        symbol: str,
        instrument_token: int,
        side: OrderSide,
        quantity: int,
        limit_price: float,
        quote: MarketQuote,
        signal_id: str | None = None,
        passive_only: bool = False,
        queue_ahead_qty: int = 0,
        execution_probability: float = 0.0,
        observed_flow_qty: int | None = None,
        wait_elapsed_sec: float = 0.0,
        max_wait_sec: float | None = None,
    ) -> OrderRecord:
        """Submit an idempotent limit order; NEVER submits live orders unless mode == LIVE."""
        if mode == TradingMode.OBSERVATION:
            raise RuntimeError("Execution engine must not place orders in OBSERVATION mode.")

        if self.has_pending_or_duplicate(symbol, signal_id):
            raise RuntimeError(f"Duplicate or pending order blocked for {symbol}")

        limit_price = KiteBrokerClient.round_to_tick(limit_price)
        if passive_only:
            if (side == OrderSide.BUY and quote.best_ask > 0 and limit_price >= quote.best_ask) or (
                side == OrderSide.SELL and quote.best_bid > 0 and limit_price <= quote.best_bid
            ):
                raise RuntimeError(f"Passive order refused for {symbol}: limit ₹{limit_price:.2f} crosses BBO")

        client_order_id = f"CL-{uuid.uuid4().hex[:14]}"
        if signal_id:
            self._active_signal_ids.add(signal_id)
        self._pending_symbols.add(symbol)

        order = OrderRecord(
            client_order_id=client_order_id,
            broker_order_id=None,
            signal_id=signal_id,
            mode=mode,
            symbol=symbol,
            instrument_token=instrument_token,
            side=side,
            order_type=OrderType.LIMIT,
            product=ProductType.MIS,
            quantity=quantity,
            limit_price=limit_price,
        )
        self._orders[client_order_id] = order

        try:
            if mode == TradingMode.PAPER:
                if passive_only:
                    return await self._execute_paper_passive(
                        order=order,
                        quote=quote,
                        queue_ahead_qty=queue_ahead_qty,
                        execution_probability=execution_probability,
                        observed_flow_qty=observed_flow_qty,
                        wait_elapsed_sec=wait_elapsed_sec,
                        max_wait_sec=max_wait_sec if max_wait_sec is not None else self._timeout_sec,
                    )
                return await self._execute_paper(order, quote)
            return await self._execute_live(order, max_wait_sec=max_wait_sec)
        finally:
            self._pending_symbols.discard(symbol)

    async def execute_exit_order(
        self,
        *,
        mode: TradingMode,
        symbol: str,
        instrument_token: int,
        position_side: OrderSide,
        quantity: int,
        quote: MarketQuote | None,
        fallback_price: float,
    ) -> OrderRecord:
        exit_side = OrderSide.SELL if position_side == OrderSide.BUY else OrderSide.BUY
        # Protective marketable limit price for reliable exit without open-ended market slippage
        if quote is not None:
            ref = quote.best_bid if exit_side == OrderSide.SELL else quote.best_ask
            buffer = max(0.05, round(ref * 0.001, 2))
            limit_price = KiteBrokerClient.round_to_tick(
                ref - buffer if exit_side == OrderSide.SELL else ref + buffer
            )
        else:
            limit_price = KiteBrokerClient.round_to_tick(fallback_price)

        order = OrderRecord(
            client_order_id=f"EXIT-{uuid.uuid4().hex[:12]}",
            broker_order_id=None,
            signal_id=None,
            mode=mode,
            symbol=symbol,
            instrument_token=instrument_token,
            side=exit_side,
            order_type=OrderType.LIMIT,
            product=ProductType.MIS,
            quantity=quantity,
            limit_price=limit_price,
        )
        self._orders[order.client_order_id] = order

        if mode == TradingMode.PAPER:
            if quote is not None:
                return await self._execute_paper(order, quote, allow_synthetic_fallback=True)
            order.filled_quantity = quantity
            order.average_fill_price = fallback_price
            order.status = OrderStatus.COMPLETE
            order.status_message = "Paper exit filled at fallback mark"
            order.updated_at = utc_now()
            return order

        return await self._execute_live(order)

    async def _execute_paper(
        self, order: OrderRecord, quote: MarketQuote, allow_synthetic_fallback: bool = False
    ) -> OrderRecord:
        levels = quote.asks if order.side == OrderSide.BUY else quote.bids
        filled_qty, avg_px, slippage_inr = self._simulate_book_fill(
            levels, order.quantity, order.limit_price, order.side
        )
        if filled_qty == 0 and allow_synthetic_fallback:
            filled_qty = order.quantity
            avg_px = order.limit_price
        if filled_qty == 0:
            order.status = OrderStatus.TIMED_OUT
            order.status_message = "Paper limit order not filled within book levels (cancelled)"
        elif filled_qty < order.quantity:
            order.filled_quantity = filled_qty
            order.average_fill_price = avg_px
            order.slippage_inr = slippage_inr
            order.status = OrderStatus.PARTIAL
            order.status_message = f"Partial fill {filled_qty}/{order.quantity}; remainder cancelled"
        else:
            order.filled_quantity = filled_qty
            order.average_fill_price = avg_px
            order.slippage_inr = slippage_inr
            order.status = OrderStatus.COMPLETE
            order.status_message = "Paper limit order filled"
        order.broker_order_id = f"PAPER-{order.client_order_id[-8:]}"
        order.updated_at = utc_now()
        return order

    async def _execute_paper_passive(
        self,
        *,
        order: OrderRecord,
        quote: MarketQuote,
        queue_ahead_qty: int,
        execution_probability: float,
        observed_flow_qty: int | None,
        wait_elapsed_sec: float,
        max_wait_sec: float,
    ) -> OrderRecord:
        filled_qty, avg_px, slippage_inr, msg = self.simulate_passive_limit_fill(
            quote=quote,
            quantity=order.quantity,
            limit_price=order.limit_price,
            side=order.side,
            queue_ahead_qty=queue_ahead_qty,
            execution_probability=execution_probability,
            observed_flow_qty=observed_flow_qty,
            wait_elapsed_sec=wait_elapsed_sec,
            max_wait_sec=max_wait_sec,
        )
        if filled_qty == 0:
            order.status = OrderStatus.TIMED_OUT
            order.status_message = msg
        elif filled_qty < order.quantity:
            order.filled_quantity = filled_qty
            order.average_fill_price = avg_px
            order.slippage_inr = slippage_inr
            order.status = OrderStatus.PARTIAL
            order.status_message = msg
        else:
            order.filled_quantity = filled_qty
            order.average_fill_price = avg_px
            order.slippage_inr = slippage_inr
            order.status = OrderStatus.COMPLETE
            order.status_message = msg
        order.broker_order_id = f"PAPER-{order.client_order_id[-8:]}"
        order.updated_at = utc_now()
        return order

    async def _execute_live(self, order: OrderRecord, max_wait_sec: float | None = None) -> OrderRecord:
        """Place live Kite LIMIT order, poll for confirmation up to timeout, and cancel unfilled remainder."""
        timeout_sec = max_wait_sec if max_wait_sec is not None else self._timeout_sec
        try:
            broker_id = await self._kite.place_order(
                symbol=order.symbol,
                side=order.side,
                quantity=order.quantity,
                order_type=order.order_type,
                price=order.limit_price,
                product=order.product,
                tag=order.client_order_id,
            )
            order.broker_order_id = broker_id
            order.status = OrderStatus.OPEN
            order.updated_at = utc_now()
        except Exception as exc:
            order.status = OrderStatus.REJECTED
            order.status_message = str(exc)
            order.updated_at = utc_now()
            logger.error("Live order placement failed", symbol=order.symbol, error=str(exc))
            return order

        deadline = asyncio.get_running_loop().time() + timeout_sec
        while asyncio.get_running_loop().time() < deadline:
            try:
                history = await self._kite.get_order_history(broker_id)
                if history:
                    latest = history[-1]
                    kite_status = str(latest.get("status", "")).upper()
                    order.filled_quantity = int(latest.get("filled_quantity", 0))
                    order.average_fill_price = float(latest.get("average_price", 0.0))
                    if kite_status == "COMPLETE":
                        order.status = OrderStatus.COMPLETE
                        order.status_message = "Confirmed filled by Zerodha Kite"
                        order.updated_at = utc_now()
                        return order
                    if kite_status in {"REJECTED", "CANCELLED"}:
                        order.status = OrderStatus[kite_status]
                        order.status_message = str(latest.get("status_message", kite_status))
                        order.updated_at = utc_now()
                        return order
            except Exception as exc:
                logger.warning("Kite order status poll error", broker_id=broker_id, error=str(exc))
            await asyncio.sleep(0.5)

        # Timeout reached: cancel open order (or remainder if partial) and fetch final fill state
        try:
            await self._kite.cancel_order(broker_id)
            final_history = await self._kite.get_order_history(broker_id)
            if final_history:
                latest = final_history[-1]
                order.filled_quantity = int(latest.get("filled_quantity", order.filled_quantity))
                order.average_fill_price = float(latest.get("average_price", order.average_fill_price))
        except Exception as exc:
            logger.warning("Cancel after timeout failed", broker_id=broker_id, error=str(exc))

        if order.filled_quantity >= order.quantity:
            order.status = OrderStatus.COMPLETE
            order.status_message = "Confirmed filled by Zerodha Kite"
        else:
            order.status = OrderStatus.PARTIAL if order.filled_quantity > 0 else OrderStatus.TIMED_OUT
            order.status_message = (
                f"Execution timeout ({timeout_sec}s): filled {order.filled_quantity}/{order.quantity}"
            )
        order.updated_at = utc_now()
        return order

    async def reconcile_live_positions(self) -> dict[str, int]:
        """Fetch net MIS positions from Zerodha Kite for reconciliation."""
        raw = await self._kite.get_positions()
        net_positions = raw.get("net", [])
        return {
            str(p["tradingsymbol"]): int(p.get("quantity", 0))
            for p in net_positions
            if p.get("product") == "MIS"
        }
