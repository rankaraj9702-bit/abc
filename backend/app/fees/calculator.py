"""Comprehensive Zerodha NSE fee schedule and pre-trade net profitability gate."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Literal

from app.core.config import FeeAndProfitSettings
from app.core.types import DepthLevel, MarketQuote, OrderSide, ProductType


@dataclass(frozen=True)
class FeeSchedule:
    """Dated Indian equity fee schedule (Zerodha + NSE + SEBI + Statutory)."""

    effective_date: str
    description: str
    # Intraday MIS rates
    intraday_brokerage_pct: float = 0.0003  # 0.03%
    intraday_brokerage_cap_per_order: float = 20.0
    intraday_stt_sell_pct: float = 0.00025  # 0.025% on sell turnover
    intraday_stamp_duty_buy_pct: float = 0.00003  # 0.003% on buy turnover
    # Delivery CNC rates (tracked for completeness & product differentiation)
    delivery_brokerage_pct: float = 0.0
    delivery_stt_both_pct: float = 0.001  # 0.1% on buy & sell
    delivery_stamp_duty_buy_pct: float = 0.00015  # 0.015% on buy turnover
    dp_charge_male_incl_gst: float = 15.34  # ₹13 + 18% GST per scrip on CNC sell
    dp_charge_female_incl_gst: float = 15.05  # ₹12.75 + 18% GST per scrip on CNC sell
    # Common exchange/regulatory charges
    nse_exchange_txn_pct: float = 0.0000307  # 0.00297% NSE + 0.0001% IPFT = 0.00307%
    sebi_turnover_pct: float = 0.000001  # ₹10 per crore = 0.0001%
    gst_rate: float = 0.18  # 18% on (brokerage + exchange + SEBI)


FEE_SCHEDULES: dict[str, FeeSchedule] = {
    "2026-01-01": FeeSchedule(
        effective_date="2026-01-01",
        description="Zerodha NSE Equity Intraday (MIS) & Delivery (CNC) Statutory Schedule (2025/2026)",
    ),
    "2024-10-01": FeeSchedule(
        effective_date="2024-10-01",
        description="Zerodha NSE Equity Revised Exchange Txn Fee Schedule (Oct 2024)",
    ),
}


@dataclass
class CostBreakdown:
    calculation_id: str
    symbol: str
    product: ProductType
    side: OrderSide
    fee_schedule_date: str
    quantity: int
    buy_price: float
    sell_price: float
    buy_value: float
    sell_value: float
    turnover: float
    capital_deployed: float
    brokerage: float
    stt: float
    exchange_charges: float
    sebi_charges: float
    stamp_duty: float
    gst: float
    dp_charges: float
    statutory_and_brokerage_total: float
    spread_cost: float
    slippage_cost: float
    slippage_pct: float
    total_estimated_cost: float
    gross_profit: float
    estimated_net_profit: float
    safety_adjusted_net_profit: float
    expected_net_return_pct: float
    estimated_stcg_tax: float
    post_tax_net_profit: float
    breakeven_price_move: float
    eligible: bool
    rejection_reasons: list[str] = field(default_factory=list)


class NetProfitabilityCalculator:
    """Calculates all Zerodha/NSE/tax/spread/slippage costs and gates unprofitable trades."""

    def __init__(
        self,
        settings: FeeAndProfitSettings | None = None,
        schedule: FeeSchedule | None = None,
    ) -> None:
        self._settings = settings or FeeAndProfitSettings()
        if schedule is not None:
            self._schedule = schedule
        else:
            self._schedule = FEE_SCHEDULES.get(
                self._settings.use_effective_fee_date,
                FEE_SCHEDULES["2026-01-01"],
            )

    @property
    def schedule(self) -> FeeSchedule:
        return self._schedule

    @property
    def settings(self) -> FeeAndProfitSettings:
        return self._settings

    def update_settings(self, settings: FeeAndProfitSettings) -> None:
        self._settings = settings
        if settings.use_effective_fee_date in FEE_SCHEDULES:
            self._schedule = FEE_SCHEDULES[settings.use_effective_fee_date]

    def calculate_order_charges(
        self,
        buy_value: float,
        sell_value: float,
        product: ProductType = ProductType.MIS,
        buy_orders: int = 1,
        sell_orders: int = 1,
        dp_gender_rate: Literal["male", "female"] | None = None,
    ) -> dict[str, float]:
        """Compute exact statutory & brokerage charges separating per-order caps and turnover charges."""
        s = self._schedule
        turnover = max(0.0, buy_value) + max(0.0, sell_value)
        if turnover <= 0:
            return {
                "brokerage": 0.0,
                "stt": 0.0,
                "exchange_charges": 0.0,
                "sebi_charges": 0.0,
                "stamp_duty": 0.0,
                "gst": 0.0,
                "dp_charges": 0.0,
                "total": 0.0,
            }

        if product == ProductType.MIS:
            # Zerodha charges min(0.03%, ₹20) per executed order on each leg
            buy_brok = (
                min(buy_value * s.intraday_brokerage_pct, s.intraday_brokerage_cap_per_order * max(1, buy_orders))
                if buy_value > 0
                else 0.0
            )
            sell_brok = (
                min(sell_value * s.intraday_brokerage_pct, s.intraday_brokerage_cap_per_order * max(1, sell_orders))
                if sell_value > 0
                else 0.0
            )
            brokerage = buy_brok + sell_brok
            stt = sell_value * s.intraday_stt_sell_pct
            stamp_duty = buy_value * s.intraday_stamp_duty_buy_pct
            dp_charges = 0.0
        else:
            brokerage = turnover * s.delivery_brokerage_pct
            stt = turnover * s.delivery_stt_both_pct
            stamp_duty = buy_value * s.delivery_stamp_duty_buy_pct
            gender = dp_gender_rate or self._settings.dp_gender_rate
            dp_charges = (
                (s.dp_charge_male_incl_gst if gender == "male" else s.dp_charge_female_incl_gst)
                if sell_value > 0
                else 0.0
            )

        exchange_charges = turnover * s.nse_exchange_txn_pct
        sebi_charges = turnover * s.sebi_turnover_pct
        gst = (brokerage + exchange_charges + sebi_charges) * s.gst_rate
        total = brokerage + stt + exchange_charges + sebi_charges + stamp_duty + gst + dp_charges

        return {
            "brokerage": round(brokerage, 4),
            "stt": round(stt, 4),
            "exchange_charges": round(exchange_charges, 4),
            "sebi_charges": round(sebi_charges, 4),
            "stamp_duty": round(stamp_duty, 4),
            "gst": round(gst, 4),
            "dp_charges": round(dp_charges, 4),
            "total": round(total, 4),
        }

    @staticmethod
    def estimate_depth_slippage(
        levels: list[DepthLevel], quantity: int, reference_price: float, is_buy: bool
    ) -> tuple[float, float, bool]:
        """Walk order-book depth to estimate realistic VWAP fill slippage and depth sufficiency.

        Returns (slippage_inr, slippage_pct, depth_sufficient).
        """
        if quantity <= 0 or reference_price <= 0:
            return 0.0, 0.0, False
        if not levels:
            return 0.0, 0.0, False

        remaining = quantity
        notional = 0.0
        for lvl in levels:
            take = min(remaining, lvl.quantity)
            notional += take * lvl.price
            remaining -= take
            if remaining == 0:
                break

        if remaining > 0:
            # Insufficient displayed depth to fill the whole order
            total_avail = quantity - remaining
            return 0.0, 100.0, False if total_avail < quantity else True

        vwap = notional / quantity
        top_price = levels[0].price
        if is_buy:
            slippage_per_share = max(0.0, vwap - top_price)
        else:
            slippage_per_share = max(0.0, top_price - vwap)

        slippage_inr = slippage_per_share * quantity
        slippage_pct = (slippage_per_share / top_price) * 100.0 if top_price > 0 else 0.0
        return round(slippage_inr, 4), round(slippage_pct, 4), True

    def cap_quantity_to_liquidity(
        self,
        quote: MarketQuote,
        side: OrderSide,
        desired_qty: int,
        max_book_fraction: float = 0.70,
        passive_spread_capture: bool = False,
    ) -> int:
        """Clamp large desired_qty to executable depth within max_slippage_pct without artificial 200% slippage blocks."""
        if desired_qty <= 1:
            return max(0, desired_qty)
        if passive_spread_capture:
            entry_lvls = quote.bids if side == OrderSide.BUY else quote.asks
            exit_lvls = quote.asks if side == OrderSide.BUY else quote.bids
        else:
            entry_lvls = quote.asks if side == OrderSide.BUY else quote.bids
            exit_lvls = quote.bids if side == OrderSide.BUY else quote.asks
        if not entry_lvls or not exit_lvls:
            return desired_qty

        max_entry = int(sum(l.quantity for l in entry_lvls) * max_book_fraction)
        max_exit = int(sum(l.quantity for l in exit_lvls) * max_book_fraction)
        hi = min(desired_qty, max(1, min(max_entry, max_exit)))
        if passive_spread_capture:
            bbo_cap = max(1, int(min(quote.best_bid_qty, quote.best_ask_qty) * 0.85))
            hi = min(hi, bbo_cap)

        def _fits(qty: int) -> bool:
            if passive_spread_capture:
                _, s_out, ok_out = self.estimate_depth_slippage(
                    exit_lvls, qty, quote.best_ask if side == OrderSide.BUY else quote.best_bid, side != OrderSide.BUY
                )
                return ok_out and round(s_out + 0.025, 4) <= self._settings.max_slippage_pct
            _, s_in, ok_in = self.estimate_depth_slippage(
                entry_lvls, qty, quote.best_ask if side == OrderSide.BUY else quote.best_bid, side == OrderSide.BUY
            )
            _, s_out, ok_out = self.estimate_depth_slippage(
                exit_lvls, qty, quote.best_bid if side == OrderSide.BUY else quote.best_ask, side != OrderSide.BUY
            )
            return ok_in and ok_out and round(s_in + s_out + 0.03, 4) <= self._settings.max_slippage_pct

        if _fits(hi):
            return hi

        # Binary search largest executable qty within max_slippage_pct
        lo = 1
        best = 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if _fits(mid):
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def evaluate_trade(
        self,
        symbol: str,
        side: OrderSide,
        quantity: int,
        expected_entry_price: float,
        expected_exit_price: float,
        quote: MarketQuote | None = None,
        product: ProductType = ProductType.MIS,
        capital_deployed: float | None = None,
        passive_spread_capture: bool = False,
    ) -> CostBreakdown:
        """Evaluate complete pre-trade costs, slippage, depth sufficiency, and net profit eligibility."""
        rejection_reasons: list[str] = []

        if quantity <= 0 or expected_entry_price <= 0 or expected_exit_price <= 0:
            rejection_reasons.append("Invalid quantity or price")

        if side == OrderSide.BUY:
            buy_price = expected_entry_price
            sell_price = expected_exit_price
        else:
            buy_price = expected_exit_price
            sell_price = expected_entry_price

        buy_value = round(buy_price * quantity, 4)
        sell_value = round(sell_price * quantity, 4)
        turnover = buy_value + sell_value
        deployed = capital_deployed if capital_deployed is not None else max(buy_value, sell_value)

        charges = self.calculate_order_charges(
            buy_value=buy_value,
            sell_value=sell_value,
            product=product,
        )

        # Spread & depth-aware slippage
        spread_cost = 0.0
        slippage_cost = 0.0
        slippage_pct = 0.0
        depth_ok = True

        if quote is not None:
            if passive_spread_capture:
                # Passive spread capture already prices entry/exit at opposite BBO sides; do not double-count
                # full spread against itself. Check depth on passive quoting side & opposite exit side, plus
                # model adverse-selection / partial-rehedge slippage.
                spread_cost = 0.0
                min_side_qty = min(quote.best_bid_qty, quote.best_ask_qty)
                if min_side_qty <= 0:
                    entry_ok = exit_ok = False
                    entry_slip = exit_slip = 0.0
                    entry_slip_pct = exit_slip_pct = 0.0
                else:
                    # Passive entry rests without crossing opposite levels; verify BBO queue & opposite depth
                    entry_bbo = quote.best_bid_qty if side == OrderSide.BUY else quote.best_ask_qty
                    exit_bbo = quote.best_ask_qty if side == OrderSide.BUY else quote.best_bid_qty
                    entry_top5 = quote.top5_bid_qty if side == OrderSide.BUY else quote.top5_ask_qty
                    exit_top5 = quote.top5_ask_qty if side == OrderSide.BUY else quote.top5_bid_qty
                    entry_ok = entry_top5 >= quantity and entry_bbo >= max(1, int(quantity * 0.25))
                    exit_ok = exit_top5 >= quantity and exit_bbo >= max(1, int(quantity * 0.25))
                    entry_slip, entry_slip_pct = 0.0, 0.0
                    exit_slip, exit_slip_pct, _ = self.estimate_depth_slippage(
                        quote.asks if side == OrderSide.BUY else quote.bids,
                        quantity,
                        expected_exit_price,
                        is_buy=(side == OrderSide.BUY),
                    )
                adverse_buffer = round(max(0.01 * quantity, turnover * 0.00012), 4)
                slippage_cost = round(entry_slip + exit_slip + adverse_buffer, 4)
                slippage_pct = round(entry_slip_pct + exit_slip_pct + ((adverse_buffer / max(1.0, deployed)) * 100.0), 4)
                depth_ok = entry_ok and exit_ok
                if not entry_ok:
                    rejection_reasons.append("Insufficient passive entry book depth for queue & quantity")
                if not exit_ok:
                    rejection_reasons.append("Insufficient opposite-side depth for controlled exit")
            else:
                # Conservative spread friction for marketable/directional orders
                spread_cost = round(quote.spread * quantity, 4)
                entry_levels = quote.asks if side == OrderSide.BUY else quote.bids
                exit_levels = quote.bids if side == OrderSide.BUY else quote.asks
                entry_slip, entry_slip_pct, entry_ok = self.estimate_depth_slippage(
                    entry_levels, quantity, expected_entry_price, is_buy=(side == OrderSide.BUY)
                )
                exit_slip, exit_slip_pct, exit_ok = self.estimate_depth_slippage(
                    exit_levels, quantity, expected_exit_price, is_buy=(side == OrderSide.SELL)
                )
                # Add conservative adverse-selection buffer (0.015% of turnover) even when BBO is thick
                adverse_buffer = round(turnover * 0.00015, 4)
                slippage_cost = round(entry_slip + exit_slip + adverse_buffer, 4)
                slippage_pct = round(entry_slip_pct + exit_slip_pct + 0.03, 4)
                depth_ok = entry_ok and exit_ok
                if not entry_ok:
                    rejection_reasons.append("Insufficient entry order-book depth for requested quantity")
                if not exit_ok:
                    rejection_reasons.append("Insufficient exit order-book depth for controlled exit")
        else:
            # Without L5 book, apply conservative default slippage estimate
            slippage_pct = round(min(self._settings.max_slippage_pct, 0.03), 4)
            slippage_cost = round(turnover * (slippage_pct / 100.0) * 0.5, 4)

        gross_profit = round(sell_value - buy_value, 4)
        total_estimated_cost = round(charges["total"] + spread_cost + slippage_cost, 4)
        estimated_net_profit = round(gross_profit - total_estimated_cost, 4)

        safety_mult = 1.0 + (self._settings.profit_safety_margin_pct / 100.0)
        safety_adjusted_net_profit = round(gross_profit - (total_estimated_cost * safety_mult), 4)
        expected_net_return_pct = round((estimated_net_profit / deployed) * 100.0, 4) if deployed > 0 else 0.0
        est_stcg_tax = round(max(0.0, estimated_net_profit) * (self._settings.stcg_tax_rate_pct / 100.0), 4)
        post_tax_net_profit = round(estimated_net_profit - est_stcg_tax, 4)
        breakeven_move = round(total_estimated_cost / quantity, 4) if quantity > 0 else 0.0

        # Strict minimum trade eligibility gates
        if estimated_net_profit <= 0:
            rejection_reasons.append(f"Non-positive estimated net profit (₹{estimated_net_profit:.2f})")
        if safety_adjusted_net_profit < self._settings.min_net_profit_inr:
            rejection_reasons.append(
                f"Safety-adjusted net profit ₹{safety_adjusted_net_profit:.2f} < minimum ₹{self._settings.min_net_profit_inr:.2f}"
            )
        if expected_net_return_pct < self._settings.min_net_return_pct:
            rejection_reasons.append(
                f"Expected net return {expected_net_return_pct:.3f}% < minimum {self._settings.min_net_return_pct:.3f}%"
            )
        if slippage_pct > self._settings.max_slippage_pct:
            rejection_reasons.append(
                f"Estimated slippage {slippage_pct:.3f}% > max allowed {self._settings.max_slippage_pct:.3f}%"
            )
        if not depth_ok:
            # Already appended above, keep explicit
            pass

        return CostBreakdown(
            calculation_id=f"FEE-{uuid.uuid4().hex[:12]}",
            symbol=symbol,
            product=product,
            side=side,
            fee_schedule_date=self._schedule.effective_date,
            quantity=quantity,
            buy_price=buy_price,
            sell_price=sell_price,
            buy_value=buy_value,
            sell_value=sell_value,
            turnover=round(turnover, 4),
            capital_deployed=round(deployed, 4),
            brokerage=charges["brokerage"],
            stt=charges["stt"],
            exchange_charges=charges["exchange_charges"],
            sebi_charges=charges["sebi_charges"],
            stamp_duty=charges["stamp_duty"],
            gst=charges["gst"],
            dp_charges=charges["dp_charges"],
            statutory_and_brokerage_total=charges["total"],
            spread_cost=spread_cost,
            slippage_cost=slippage_cost,
            slippage_pct=slippage_pct,
            total_estimated_cost=total_estimated_cost,
            gross_profit=gross_profit,
            estimated_net_profit=estimated_net_profit,
            safety_adjusted_net_profit=safety_adjusted_net_profit,
            expected_net_return_pct=expected_net_return_pct,
            estimated_stcg_tax=est_stcg_tax,
            post_tax_net_profit=post_tax_net_profit,
            breakeven_price_move=breakeven_move,
            eligible=len(rejection_reasons) == 0,
            rejection_reasons=rejection_reasons,
        )
