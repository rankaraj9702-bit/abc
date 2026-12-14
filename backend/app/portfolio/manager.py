"""Portfolio tracker, live net P&L valuation, performance analytics, and Automatic Exit Engine."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.core.config import ExitSettings
from app.core.types import ExitReason, MarketQuote, OrderSide, ProductType, utc_now
from app.fees.calculator import NetProfitabilityCalculator

IST = timezone(timedelta(hours=5, minutes=30))


def is_in_eod_squareoff_window(mode: str, eod_time_ist: str, now_utc: datetime | None = None) -> bool:
    """Return True when positions must square off and new intraday entries must be blocked."""
    now = now_utc or utc_now()
    now_ist = now.astimezone(IST)
    eod_h, eod_m = [int(x) for x in eod_time_ist.split(":")]
    ist_hm = (now_ist.hour, now_ist.minute)
    if mode == "live":
        return ist_hm >= (eod_h, eod_m)
    # In paper mode, only enforce EOD square-off during Mon-Fri NSE closing window (15:15-15:35 IST)
    # so weekend / after-hours simulator testing does not immediately close every trade.
    return now_ist.weekday() < 5 and (eod_h, eod_m) <= ist_hm < (15, 35)


@dataclass
class OpenPosition:
    position_id: str
    symbol: str
    instrument_token: int
    sector: str
    mode: str
    side: OrderSide
    quantity: int
    entry_price: float
    current_price: float
    stop_loss: float
    target_price: float
    trailing_stop: float
    entry_charges: float
    estimated_exit_charges: float = 0.0
    gross_pnl: float = 0.0
    estimated_net_pnl: float = 0.0
    peak_price: float = 0.0
    trough_price: float = 0.0
    opened_at: datetime = field(default_factory=utc_now)
    is_spread_capture: bool = False


@dataclass
class ClosedTrade:
    transaction_id: str
    position_id: str
    symbol: str
    mode: str
    side: OrderSide
    quantity: int
    entry_price: float
    exit_price: float
    gross_pnl: float
    total_charges: float
    net_pnl: float
    capital_deployed: float
    net_return_pct: float
    exit_reason: ExitReason
    opened_at: datetime
    closed_at: datetime


class PortfolioAndExitManager:
    """Manages open/closed positions and computes exit triggers strictly on estimated net realizable P&L."""

    def __init__(
        self,
        starting_capital: float,
        exit_settings: ExitSettings,
        fee_calculator: NetProfitabilityCalculator,
    ) -> None:
        self._starting_capital = starting_capital
        self._available_capital = starting_capital
        self._exit_settings = exit_settings
        self._fee_calc = fee_calculator
        self._open_positions: dict[str, OpenPosition] = {}
        self._closed_trades: list[ClosedTrade] = []
        self._equity_curve: list[float] = [starting_capital]

    @property
    def starting_capital(self) -> float:
        return self._starting_capital

    @property
    def available_capital(self) -> float:
        return round(self._available_capital, 2)

    @property
    def open_positions(self) -> list[OpenPosition]:
        return list(self._open_positions.values())

    @property
    def closed_trades(self) -> list[ClosedTrade]:
        return list(self._closed_trades)

    def set_paper_capital(self, starting_capital: float, reset_session: bool = True) -> None:
        """Update or top-up paper starting/available capital safely."""
        if starting_capital <= 0:
            raise ValueError("Starting capital must be greater than zero.")
        target_cap = round(starting_capital, 2)
        if self._open_positions:
            if not reset_session and target_cap >= self._starting_capital:
                delta = round(target_cap - self._starting_capital, 2)
                self._starting_capital = target_cap
                self._available_capital = round(self._available_capital + delta, 2)
                self._equity_curve.append(round(self._available_capital + self.total_capital_deployed(), 2))
                return
            raise RuntimeError("Close all open positions before resetting or decreasing paper capital.")
        self._starting_capital = target_cap
        self._available_capital = target_cap
        if reset_session:
            self._closed_trades.clear()
            self._equity_curve = [self._starting_capital]
        else:
            self._equity_curve.append(self._starting_capital)

    def sync_live_funds(self, available_funds: float) -> None:
        """Align portfolio available capital with live Zerodha equity funds."""
        funds = round(max(0.0, available_funds), 2)
        self._available_capital = funds
        if not self._closed_trades and not self._open_positions:
            self._starting_capital = funds
            self._equity_curve = [funds]

    def get_open_position_for_symbol(self, symbol: str) -> OpenPosition | None:
        for pos in self._open_positions.values():
            if pos.symbol == symbol:
                return pos
        return None

    def total_capital_deployed(self) -> float:
        return round(sum(p.entry_price * p.quantity for p in self._open_positions.values()), 2)

    def symbol_exposure(self, symbol: str) -> float:
        return round(
            sum(p.entry_price * p.quantity for p in self._open_positions.values() if p.symbol == symbol), 2
        )

    def sector_exposure(self, sector: str) -> float:
        return round(
            sum(p.entry_price * p.quantity for p in self._open_positions.values() if p.sector == sector), 2
        )

    def open_position(
        self,
        *,
        symbol: str,
        instrument_token: int,
        sector: str,
        mode: str,
        side: OrderSide,
        quantity: int,
        entry_price: float,
        stop_loss: float,
        target_price: float,
        is_spread_capture: bool = False,
    ) -> OpenPosition:
        notional = entry_price * quantity
        entry_charges_dict = self._fee_calc.calculate_order_charges(
            buy_value=notional if side == OrderSide.BUY else 0.0,
            sell_value=notional if side == OrderSide.SELL else 0.0,
            product=ProductType.MIS,
        )
        trail_dist = entry_price * (self._exit_settings.default_trailing_stop_pct / 100.0)
        trailing_stop = round(
            entry_price - trail_dist if side == OrderSide.BUY else entry_price + trail_dist, 2
        )
        pos = OpenPosition(
            position_id=f"POS-{uuid.uuid4().hex[:10]}",
            symbol=symbol,
            instrument_token=instrument_token,
            sector=sector,
            mode=mode,
            side=side,
            quantity=quantity,
            entry_price=entry_price,
            current_price=entry_price,
            stop_loss=stop_loss,
            target_price=target_price,
            trailing_stop=trailing_stop,
            entry_charges=entry_charges_dict["total"],
            peak_price=entry_price,
            trough_price=entry_price,
            is_spread_capture=is_spread_capture,
        )
        self._available_capital -= notional
        self._open_positions[pos.position_id] = pos
        self._revalue_position(pos, entry_price)
        return pos

    def _revalue_position(self, pos: OpenPosition, mark_price: float) -> None:
        pos.current_price = mark_price
        if pos.side == OrderSide.BUY:
            pos.peak_price = max(pos.peak_price, mark_price)
            new_trail = round(pos.peak_price * (1.0 - self._exit_settings.default_trailing_stop_pct / 100.0), 2)
            pos.trailing_stop = max(pos.trailing_stop, new_trail)
            pos.gross_pnl = round((mark_price - pos.entry_price) * pos.quantity, 2)
            exit_charges = self._fee_calc.calculate_order_charges(
                buy_value=0.0, sell_value=mark_price * pos.quantity, product=ProductType.MIS
            )["total"]
        else:
            pos.trough_price = min(pos.trough_price, mark_price)
            new_trail = round(pos.trough_price * (1.0 + self._exit_settings.default_trailing_stop_pct / 100.0), 2)
            pos.trailing_stop = min(pos.trailing_stop, new_trail)
            pos.gross_pnl = round((pos.entry_price - mark_price) * pos.quantity, 2)
            exit_charges = self._fee_calc.calculate_order_charges(
                buy_value=mark_price * pos.quantity, sell_value=0.0, product=ProductType.MIS
            )["total"]

        pos.estimated_exit_charges = round(exit_charges, 2)
        pos.estimated_net_pnl = round(pos.gross_pnl - pos.entry_charges - pos.estimated_exit_charges, 2)

        # Once a quick trade clears brokerage & taxes by >= ₹12 net, lock trailing stop above breakeven
        if pos.estimated_net_pnl >= 12.0 and pos.quantity > 0:
            round_trip_fee_per_share = (pos.entry_charges + pos.estimated_exit_charges + 2.0) / pos.quantity
            if pos.side == OrderSide.BUY:
                pos.trailing_stop = max(pos.trailing_stop, round(pos.entry_price + round_trip_fee_per_share, 2))
            else:
                pos.trailing_stop = min(pos.trailing_stop, round(pos.entry_price - round_trip_fee_per_share, 2))

    def mark_to_market_and_check_exits(
        self,
        quotes_by_symbol: dict[str, MarketQuote],
        *,
        emergency_stop: bool = False,
        max_loss_per_trade: float = 500.0,
        max_spread_pct: float = 0.25,
        now_utc: datetime | None = None,
    ) -> list[tuple[OpenPosition, ExitReason, float]]:
        """Update MTM net P&L and return positions that must exit immediately."""
        now = now_utc or utc_now()
        is_eod_window = is_in_eod_squareoff_window(
            "paper", self._exit_settings.eod_squareoff_time_ist, now_utc=now
        )
        is_eod_live = is_in_eod_squareoff_window(
            "live", self._exit_settings.eod_squareoff_time_ist, now_utc=now
        )

        exits: list[tuple[OpenPosition, ExitReason, float]] = []

        for pos in list(self._open_positions.values()):
            is_eod = is_eod_live if pos.mode == "live" else is_eod_window
            q = quotes_by_symbol.get(pos.symbol)
            if q is None:
                if emergency_stop or is_eod:
                    exits.append((pos, ExitReason.EMERGENCY_EXIT if emergency_stop else ExitReason.EOD_SQUAREOFF, pos.current_price))
                continue

            # Realistic executable exit mark: best bid for LONG, best ask for SHORT
            mark_price = q.best_bid if (pos.side == OrderSide.BUY and q.best_bid > 0) else (
                q.best_ask if (pos.side == OrderSide.SELL and q.best_ask > 0) else q.ltp
            )
            self._revalue_position(pos, mark_price)

            if emergency_stop:
                exits.append((pos, ExitReason.EMERGENCY_EXIT, mark_price))
                continue

            if is_eod:
                exits.append((pos, ExitReason.EOD_SQUAREOFF, mark_price))
                continue

            # Optional liquidity deterioration exit (disabled by default & skipped on L1 public feed where depth is inferred)
            if self._exit_settings.exit_on_liquidity_deterioration and q.has_l2_depth:
                exit_depth = q.top5_bid_qty if pos.side == OrderSide.BUY else q.top5_ask_qty
                if exit_depth < pos.quantity * 1.1 or q.spread_pct > max_spread_pct * 1.8:
                    exits.append((pos, ExitReason.LIQUIDITY_DETERIORATION, mark_price))
                    continue

            # Max loss per trade in NET terms
            if pos.estimated_net_pnl <= -abs(max_loss_per_trade):
                exits.append((pos, ExitReason.MAX_ADVERSE_MOVE, mark_price))
                continue

            # Target profit evaluated on NET realizable P&L, not gross movement
            target_net_inr = max(
                self._fee_calc.settings.min_net_profit_inr,
                pos.entry_price * pos.quantity * (self._exit_settings.default_profit_target_pct / 100.0) * 0.65,
            )
            holding_sec = (now - pos.opened_at).total_seconds()

            # For spread-capture inventory: actively exit at current executable opposite-side BBO
            # rather than waiting indefinitely for the original spread to stay wide.
            if pos.is_spread_capture:
                opp_passive_px = q.best_ask if pos.side == OrderSide.BUY else q.best_bid
                # 1. Opposite executable side already locks net profit >= min buffer
                if pos.estimated_net_pnl >= self._fee_calc.settings.min_net_profit_inr and (
                    (pos.side == OrderSide.BUY and mark_price >= pos.target_price)
                    or (pos.side == OrderSide.SELL and mark_price <= pos.target_price)
                    or holding_sec >= min(30.0, self._exit_settings.max_inventory_holding_sec * 0.35)
                ):
                    exits.append((pos, ExitReason.NET_PROFIT_TARGET, mark_price))
                    continue
                # 2. If opposite passive side or collapsed spread now yields negative expected net return -> controlled exit
                opp_gross = (
                    (opp_passive_px - pos.entry_price) * pos.quantity
                    if pos.side == OrderSide.BUY
                    else (pos.entry_price - opp_passive_px) * pos.quantity
                )
                opp_expected_net = opp_gross - pos.entry_charges - pos.estimated_exit_charges
                if holding_sec >= 5.0 and (
                    opp_expected_net < 0
                    or (q.spread < 0.10 and pos.estimated_net_pnl < -self._fee_calc.settings.min_net_profit_inr)
                ):
                    exits.append((pos, ExitReason.MAX_ADVERSE_MOVE, mark_price))
                    continue

            if pos.side == OrderSide.BUY:
                if mark_price >= pos.target_price and pos.estimated_net_pnl >= target_net_inr:
                    exits.append((pos, ExitReason.NET_PROFIT_TARGET, mark_price))
                    continue
                if mark_price <= pos.stop_loss:
                    exits.append((pos, ExitReason.STOP_LOSS, mark_price))
                    continue
                if pos.peak_price > pos.entry_price and mark_price <= pos.trailing_stop and pos.estimated_net_pnl > 0:
                    exits.append((pos, ExitReason.TRAILING_STOP, mark_price))
                    continue
            else:
                if mark_price <= pos.target_price and pos.estimated_net_pnl >= target_net_inr:
                    exits.append((pos, ExitReason.NET_PROFIT_TARGET, mark_price))
                    continue
                if mark_price >= pos.stop_loss:
                    exits.append((pos, ExitReason.STOP_LOSS, mark_price))
                    continue
                if pos.trough_price < pos.entry_price and mark_price >= pos.trailing_stop and pos.estimated_net_pnl > 0:
                    exits.append((pos, ExitReason.TRAILING_STOP, mark_price))
                    continue

            if pos.is_spread_capture:
                if holding_sec >= self._exit_settings.max_inventory_holding_sec:
                    exits.append((pos, ExitReason.MAX_HOLDING_DURATION, mark_price))
                    continue
            elif holding_sec >= self._exit_settings.max_holding_duration_sec:
                # Avoid abruptly chopping an actively profitable trade before 1.5x max duration; tighten trail instead
                if pos.estimated_net_pnl > 0 and holding_sec < self._exit_settings.max_holding_duration_sec * 1.5:
                    if pos.side == OrderSide.BUY and pos.peak_price > pos.entry_price:
                        tight_trail = round(pos.entry_price + 0.55 * (pos.peak_price - pos.entry_price), 2)
                        pos.trailing_stop = max(pos.trailing_stop, tight_trail)
                    elif pos.side == OrderSide.SELL and pos.trough_price < pos.entry_price:
                        tight_trail = round(pos.entry_price - 0.55 * (pos.entry_price - pos.trough_price), 2)
                        pos.trailing_stop = min(pos.trailing_stop, tight_trail)
                    continue
                exits.append((pos, ExitReason.MAX_HOLDING_DURATION, mark_price))
                continue

        return exits

    def close_position(
        self, position_id: str, exit_price: float, exit_reason: ExitReason, closed_at: datetime | None = None
    ) -> ClosedTrade:
        pos = self._open_positions.pop(position_id)
        ts = closed_at or utc_now()
        if pos.side == OrderSide.BUY:
            buy_val = pos.entry_price * pos.quantity
            sell_val = exit_price * pos.quantity
        else:
            buy_val = exit_price * pos.quantity
            sell_val = pos.entry_price * pos.quantity

        charges = self._fee_calc.calculate_order_charges(
            buy_value=buy_val, sell_value=sell_val, product=ProductType.MIS
        )
        gross_pnl = round(sell_val - buy_val, 2)
        total_charges = round(charges["total"], 2)
        net_pnl = round(gross_pnl - total_charges, 2)
        deployed = round(pos.entry_price * pos.quantity, 2)
        ret_pct = round((net_pnl / deployed) * 100.0, 4) if deployed > 0 else 0.0

        self._available_capital += deployed + net_pnl
        self._equity_curve.append(round(self._equity_curve[-1] + net_pnl, 2))

        trade = ClosedTrade(
            transaction_id=f"TX-{uuid.uuid4().hex[:10]}",
            position_id=pos.position_id,
            symbol=pos.symbol,
            mode=pos.mode,
            side=pos.side,
            quantity=pos.quantity,
            entry_price=pos.entry_price,
            exit_price=exit_price,
            gross_pnl=gross_pnl,
            total_charges=total_charges,
            net_pnl=net_pnl,
            capital_deployed=deployed,
            net_return_pct=ret_pct,
            exit_reason=exit_reason,
            opened_at=pos.opened_at,
            closed_at=ts,
        )
        self._closed_trades.append(trade)
        return trade

    def analytics_summary(self) -> dict[str, Any]:
        trades = self._closed_trades
        n = len(trades)
        wins = [t for t in trades if t.net_pnl > 0]
        losses = [t for t in trades if t.net_pnl <= 0]
        total_net = round(sum(t.net_pnl for t in trades), 2)
        total_gross = round(sum(t.gross_pnl for t in trades), 2)
        total_charges = round(sum(t.total_charges for t in trades), 2)
        unrealized_net = round(sum(p.estimated_net_pnl for p in self._open_positions.values()), 2)

        sum_win = sum(t.net_pnl for t in wins)
        sum_loss_abs = abs(sum(t.net_pnl for t in losses))
        profit_factor = round(sum_win / sum_loss_abs, 2) if sum_loss_abs > 0 else (99.9 if sum_win > 0 else 0.0)

        # Max drawdown across equity curve
        peak = self._starting_capital
        max_dd_pct = 0.0
        for eq in self._equity_curve:
            peak = max(peak, eq)
            if peak > 0:
                max_dd_pct = max(max_dd_pct, ((peak - eq) / peak) * 100.0)

        # Per-trade Sharpe approximation
        sharpe = 0.0
        if n >= 2:
            rets = [t.net_return_pct for t in trades]
            mean_r = sum(rets) / n
            var_r = sum((r - mean_r) ** 2 for r in rets) / (n - 1)
            std_r = math.sqrt(var_r)
            if std_r > 0:
                sharpe = round((mean_r / std_r) * math.sqrt(n), 2)

        tax_rate_pct = self._fee_calc.settings.stcg_tax_rate_pct
        estimated_stcg_tax = round(max(0.0, total_net) * (tax_rate_pct / 100.0), 2)
        actual_post_tax_profit = round(total_gross - total_charges - estimated_stcg_tax, 2)
        charges_drag_pct = round((total_charges / total_gross) * 100.0, 1) if total_gross > 0 else 0.0

        return {
            "starting_capital": self._starting_capital,
            "available_capital": self.available_capital,
            "capital_deployed": self.total_capital_deployed(),
            "daily_pnl": round(total_net + unrealized_net, 2),
            "realized_net_pnl": total_net,
            "unrealized_net_pnl": unrealized_net,
            "total_gross_pnl": total_gross,
            "total_brokerage_and_taxes": total_charges,
            "stcg_tax_rate_pct": tax_rate_pct,
            "estimated_stcg_tax": estimated_stcg_tax,
            "actual_post_tax_profit": actual_post_tax_profit,
            "charges_drag_pct": charges_drag_pct,
            "total_trades": n,
            "winning_trades": len(wins),
            "losing_trades": len(losses),
            "win_rate_pct": round((len(wins) / n) * 100.0, 2) if n > 0 else 0.0,
            "avg_profit_per_trade": round(sum_win / len(wins), 2) if wins else 0.0,
            "avg_loss_per_trade": round(-sum_loss_abs / len(losses), 2) if losses else 0.0,
            "profit_factor": profit_factor,
            "max_drawdown_pct": round(max_dd_pct, 2),
            "return_on_capital_pct": round((total_net / self._starting_capital) * 100.0, 2)
            if self._starting_capital > 0
            else 0.0,
            "sharpe_ratio": sharpe,
            "equity_curve": self._equity_curve[-100:],
        }
