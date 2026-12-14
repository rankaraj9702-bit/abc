"""Pure Bid-Ask Spread Capture Strategy Engine (no directional/momentum/breakout entry signals)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.core.types import MarketQuote, SignalAction, utc_now
from app.market_data.hub import MarketDataHub
from app.scanner.engine import ScannedStock


def _round_tick(price: float, tick: float = 0.05) -> float:
    if tick <= 0:
        return round(price, 2)
    return round(round(price / tick) * tick, 2)


@dataclass
class StrategyConfig:
    """Configuration for pure passive bid-ask spread capture."""

    micro_intervals_sec: list[int] = field(default_factory=lambda: [1, 5, 10, 30, 60])
    min_obi_threshold: float = 0.22
    min_spread_inr: float = 0.10
    min_spread_pct_for_entry: float = 0.14
    max_spread_pct_for_entry: float = 1.25
    min_volume_breakout_ratio: float = 1.6
    max_extension_from_vwap_pct: float = 1.25
    target_return_pct: float = 0.32
    stop_loss_pct: float = 0.22
    min_composite_confidence: float = 0.55
    tick_size: float = 0.05
    step_inside_min_ticks: int = 22
    min_bbo_qty: int = 100
    max_adverse_mid_drift_pct: float = 0.10
    min_execution_probability: float = 0.35


@dataclass
class StrategySignal:
    signal_id: str
    symbol: str
    instrument_token: int
    action: SignalAction
    strategy_name: str
    confidence: float
    entry_price: float
    expected_exit_price: float
    stop_loss_price: float
    order_book_imbalance: float
    spread_score: float
    volume_breakout_score: float
    micro_momentum_score: float
    indicators: dict[str, Any]
    reason: str
    created_at: datetime = field(default_factory=utc_now)
    passive_only: bool = True
    queue_ahead_qty: int = 0
    execution_probability: float = 0.0
    tick_size: float = 0.05


class CompositeIntradayStrategy:
    """Evaluates pure two-sided bid-ask spread capture opportunities with passive queue modeling.

    All momentum, breakout, EMA/RSI/VWAP/ORB trend-prediction entry rules are removed.
    Entry decisions rely strictly on executable bid/ask spread, depth & queue position,
    execution probability, spread stability, and absence of adverse mid-price drift.
    """

    def __init__(self, market_hub: MarketDataHub, config: StrategyConfig | None = None) -> None:
        self._hub = market_hub
        self._config = config or StrategyConfig()

    @staticmethod
    def compute_order_book_imbalance(quote: MarketQuote, levels: int = 5) -> float:
        bid_qty = sum(lvl.quantity for lvl in quote.bids[:levels])
        ask_qty = sum(lvl.quantity for lvl in quote.asks[:levels])
        denom = bid_qty + ask_qty
        if denom <= 0:
            return 0.0
        return round((bid_qty - ask_qty) / denom, 4)

    @staticmethod
    def _hold_signal(quote: MarketQuote, obi: float, spread_score: float, reason: str, extra: dict[str, Any] | None = None) -> StrategySignal:
        return StrategySignal(
            signal_id=f"SIG-{uuid.uuid4().hex[:10].upper()}",
            symbol=quote.symbol,
            instrument_token=quote.instrument_token,
            action=SignalAction.HOLD,
            strategy_name="PURE_SPREAD_CAPTURE",
            confidence=0.0,
            entry_price=quote.ltp,
            expected_exit_price=quote.ltp,
            stop_loss_price=quote.ltp,
            order_book_imbalance=obi,
            spread_score=spread_score,
            volume_breakout_score=0.0,
            micro_momentum_score=0.0,
            indicators={"mode": "PURE_SPREAD_CAPTURE", **(extra or {})},
            reason=reason,
            passive_only=True,
            queue_ahead_qty=0,
            execution_probability=0.0,
        )

    def evaluate(self, quote: MarketQuote, scanned: ScannedStock) -> StrategySignal:
        cfg = self._config
        tick = cfg.tick_size
        obi = self.compute_order_book_imbalance(quote)

        # 1. Require genuine two-sided order book with non-zero BBO depth
        if quote.best_bid <= 0 or quote.best_ask <= quote.best_bid:
            return self._hold_signal(quote, obi, 0.0, "Missing valid two-sided best bid and best ask")
        if quote.best_bid_qty <= 0 or quote.best_ask_qty <= 0:
            return self._hold_signal(quote, obi, 0.0, "Zero displayed quantity at BBO")
        if min(quote.best_bid_qty, quote.best_ask_qty) < cfg.min_bbo_qty:
            return self._hold_signal(
                quote,
                obi,
                0.0,
                f"Insufficient BBO depth ({min(quote.best_bid_qty, quote.best_ask_qty)} < {cfg.min_bbo_qty})",
            )

        spread_inr = round(quote.best_ask - quote.best_bid, 4)
        spread_pct = round(quote.spread_pct, 4)
        spread_ticks = max(1, round(spread_inr / tick))
        spread_score = round(min(1.0, spread_pct / max(cfg.min_spread_pct_for_entry, 0.01)), 4)

        if spread_inr < cfg.min_spread_inr or spread_pct < cfg.min_spread_pct_for_entry:
            return self._hold_signal(
                quote,
                obi,
                spread_score,
                f"Spread too narrow for cost-positive capture (₹{spread_inr:.2f} / {spread_pct:.3f}%)",
                {"spread_inr": spread_inr, "spread_pct": spread_pct, "spread_ticks": spread_ticks},
            )
        if spread_pct > cfg.max_spread_pct_for_entry:
            return self._hold_signal(
                quote,
                obi,
                0.0,
                f"Spread {spread_pct:.3f}% exceeds illiquid safety ceiling {cfg.max_spread_pct_for_entry:.3f}%",
                {"spread_inr": spread_inr, "spread_pct": spread_pct, "spread_ticks": spread_ticks},
            )

        # 2. Check tick-level spread compression, liquidity deterioration & adverse mid-price drift
        dynamics = self._hub.compute_spread_dynamics(quote.symbol)
        if dynamics.available:
            if dynamics.spread_narrowing:
                return self._hold_signal(
                    quote,
                    obi,
                    spread_score,
                    f"Spread narrowing (₹{dynamics.current_spread_inr:.2f} vs prev ₹{dynamics.prev_spread_inr:.2f})",
                )
            if dynamics.depth_deteriorating:
                return self._hold_signal(
                    quote,
                    obi,
                    spread_score,
                    f"Liquidity deteriorating at BBO (min qty {dynamics.min_bbo_qty})",
                )

        mid_drift = dynamics.mid_drift_pct if dynamics.available else 0.0
        if abs(mid_drift) > cfg.max_adverse_mid_drift_pct:
            return self._hold_signal(
                quote,
                obi,
                spread_score,
                f"Adverse mid-price drift {mid_drift:+.3f}% creates toxic passive-fill risk",
                {"mid_drift_pct": mid_drift},
            )

        # 3. Determine passive limit prices (never cross opposite BBO)
        step = tick if spread_ticks >= cfg.step_inside_min_ticks else 0.0
        passive_bid = _round_tick(quote.best_bid + step, tick)
        passive_ask = _round_tick(quote.best_ask - step, tick)
        if passive_ask <= passive_bid:
            return self._hold_signal(quote, obi, spread_score, "Zero capturable spread after passive tick placement")

        # Choose resting side purely from queue protection & non-adverse mid stability (NOT directional prediction):
        # Prefer passive BUY when bid queue depth >= 75% of ask queue and mid isn't sliding down;
        # else passive SELL when ask queue is well-supported and mid isn't spiking up.
        buy_side_safe = mid_drift >= -(cfg.max_adverse_mid_drift_pct * 0.5)
        sell_side_safe = mid_drift <= (cfg.max_adverse_mid_drift_pct * 0.5)

        if buy_side_safe and (quote.best_bid_qty >= quote.best_ask_qty * 0.75 or not sell_side_safe):
            action = SignalAction.BUY
            entry_price = passive_bid
            expected_exit_price = passive_ask
            raw_queue = quote.best_bid_qty
        elif sell_side_safe:
            action = SignalAction.SELL
            entry_price = passive_ask
            expected_exit_price = passive_bid
            raw_queue = quote.best_ask_qty
        else:
            return self._hold_signal(
                quote,
                obi,
                spread_score,
                f"Both passive sides exposed to mid drift ({mid_drift:+.3f}%)",
            )

        # Queue position ahead: front-of-queue competing qty when stepping inside spread, full BBO queue otherwise
        queue_ahead = raw_queue if step == 0.0 else max(25, int(raw_queue * 0.12))
        capturable_inr = round(abs(expected_exit_price - entry_price), 4)
        capturable_pct = round((capturable_inr / max(entry_price, 0.01)) * 100.0, 4)

        # Estimate execution probability from queue depth, spread width, and recent volume flow
        depth_balance = min(quote.best_bid_qty, quote.best_ask_qty) / max(quote.best_bid_qty, quote.best_ask_qty, 1)
        vol_flow_score = 0.5 if not dynamics.available else min(1.0, max(0.25, dynamics.volume_delta / max(1, queue_ahead)))
        queue_score = 0.85 if step > 0.0 else max(0.30, min(0.85, 1500.0 / max(queue_ahead, 100)))
        exec_prob = round(min(0.95, 0.45 * queue_score + 0.30 * vol_flow_score + 0.25 * depth_balance), 4)

        if exec_prob < cfg.min_execution_probability:
            return self._hold_signal(
                quote,
                obi,
                spread_score,
                f"Low passive execution probability ({exec_prob:.2f} < {cfg.min_execution_probability:.2f})",
                {"queue_ahead_qty": queue_ahead, "execution_probability": exec_prob},
            )

        # Protective hard stop just beyond expected capture risk envelope
        risk_dist = max(tick * 2.0, round(capturable_inr * 1.35, 2), round(entry_price * (cfg.stop_loss_pct / 100.0), 2))
        stop_loss_price = _round_tick(
            max(tick, entry_price - risk_dist) if action == SignalAction.BUY else entry_price + risk_dist,
            tick,
        )

        confidence = round(min(0.95, 0.45 * min(1.0, capturable_pct / 0.25) + 0.35 * exec_prob + 0.20 * depth_balance), 4)
        if confidence < cfg.min_composite_confidence:
            return self._hold_signal(
                quote,
                obi,
                spread_score,
                f"Spread capture confidence {confidence:.2f} < {cfg.min_composite_confidence:.2f}",
            )

        return StrategySignal(
            signal_id=f"SIG-{uuid.uuid4().hex[:10].upper()}",
            symbol=quote.symbol,
            instrument_token=quote.instrument_token,
            action=action,
            strategy_name="PURE_SPREAD_CAPTURE",
            confidence=confidence,
            entry_price=entry_price,
            expected_exit_price=expected_exit_price,
            stop_loss_price=stop_loss_price,
            order_book_imbalance=obi,
            spread_score=spread_score,
            volume_breakout_score=0.0,
            micro_momentum_score=0.0,
            indicators={
                "mode": "PURE_SPREAD_CAPTURE",
                "spread_inr": spread_inr,
                "spread_pct": spread_pct,
                "spread_ticks": spread_ticks,
                "step_inside_tick": step,
                "capturable_spread_inr": capturable_inr,
                "capturable_spread_pct": capturable_pct,
                "queue_ahead_qty": queue_ahead,
                "execution_probability": exec_prob,
                "mid_drift_pct": mid_drift,
                "depth_balance": round(depth_balance, 3),
                "scanned_liquidity": scanned.liquidity_score,
            },
            reason=(
                f"Passive {action.value} @ ₹{entry_price:.2f} -> target ₹{expected_exit_price:.2f} "
                f"(capturable ₹{capturable_inr:.2f} / {capturable_pct:.3f}%, p_fill={exec_prob:.2f}, q_ahead={queue_ahead})"
            ),
            passive_only=True,
            queue_ahead_qty=queue_ahead,
            execution_probability=exec_prob,
            tick_size=tick,
        )
