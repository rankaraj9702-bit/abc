"""Market data store, staleness monitor, and multi-interval micro-bar aggregator."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.core.types import MarketQuote, utc_now

IST = timezone(timedelta(hours=5, minutes=30))


SUPPORTED_MICRO_INTERVALS_SEC: tuple[int, ...] = (1, 5, 10, 30, 60)


@dataclass
class TickRecord:
    timestamp: datetime
    ltp: float
    volume: int
    best_bid: float
    best_ask: float
    spread_pct: float
    bid_qty: int = 0
    ask_qty: int = 0


@dataclass
class SpreadDynamicsMetrics:
    available: bool
    current_spread_inr: float
    current_spread_pct: float
    prev_spread_inr: float
    avg_recent_spread_inr: float
    spread_narrowing: bool
    mid_drift_pct: float
    min_bbo_qty: int
    depth_deteriorating: bool
    volume_delta: int
    sample_count: int


@dataclass
class MicroMomentumMetrics:
    interval_sec: int
    available: bool
    return_pct: float
    volume_delta: int
    sample_count: int
    reason: str = ""


@dataclass
class SymbolMarketState:
    latest_quote: MarketQuote
    ticks: deque[TickRecord] = field(default_factory=lambda: deque(maxlen=1500))
    last_received_at: datetime = field(default_factory=utc_now)


class MarketDataHub:
    """In-memory real-time quote cache, freshness checker, and micro-momentum calculator."""

    def __init__(self, stale_threshold_sec: float = 5.0) -> None:
        self._stale_threshold_sec = stale_threshold_sec
        self._by_symbol: dict[str, SymbolMarketState] = {}
        self._last_global_tick_at: Optional[datetime] = None

    def update_stale_threshold(self, stale_threshold_sec: float) -> None:
        self._stale_threshold_sec = stale_threshold_sec

    def ingest_quote(self, quote: MarketQuote) -> None:
        now = utc_now()
        self._last_global_tick_at = now
        ts = quote.timestamp
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=IST).astimezone(timezone.utc)
        else:
            ts = ts.astimezone(timezone.utc)
        rec = TickRecord(
            timestamp=ts,
            ltp=quote.ltp,
            volume=quote.volume,
            best_bid=quote.best_bid,
            best_ask=quote.best_ask,
            spread_pct=quote.spread_pct,
            bid_qty=quote.best_bid_qty,
            ask_qty=quote.best_ask_qty,
        )
        state = self._by_symbol.get(quote.symbol)
        if state is None:
            state = SymbolMarketState(latest_quote=quote, last_received_at=now)
            state.ticks.append(rec)
            self._by_symbol[quote.symbol] = state
        else:
            state.latest_quote = quote
            state.last_received_at = now
            state.ticks.append(rec)

    def get_quote(self, symbol: str) -> MarketQuote | None:
        state = self._by_symbol.get(symbol)
        return state.latest_quote if state else None

    def all_quotes(self) -> list[MarketQuote]:
        return [st.latest_quote for st in self._by_symbol.values()]

    def clear_synthetic(self) -> int:
        """Remove synthetic simulator quotes when transitioning to real Zerodha LIVE feed."""
        to_remove = [sym for sym, st in self._by_symbol.items() if st.latest_quote.is_synthetic]
        for sym in to_remove:
            self._by_symbol.pop(sym, None)
        if not self._by_symbol:
            self._last_global_tick_at = None
        return len(to_remove)

    def get_freshness_age_sec(self, symbol: str | None = None) -> float:
        now = utc_now()
        if symbol is not None:
            st = self._by_symbol.get(symbol)
            if st is None:
                return float("inf")
            return max(0.0, (now - st.last_received_at).total_seconds())
        if self._last_global_tick_at is None:
            return float("inf")
        return max(0.0, (now - self._last_global_tick_at).total_seconds())

    def is_stale(self, symbol: str | None = None) -> bool:
        return self.get_freshness_age_sec(symbol) > self._stale_threshold_sec

    def compute_micro_momentum(self, symbol: str, interval_sec: int) -> MicroMomentumMetrics:
        """Compute return & volume delta over exact lookback without fabricating false precision."""
        if interval_sec not in SUPPORTED_MICRO_INTERVALS_SEC:
            return MicroMomentumMetrics(
                interval_sec=interval_sec,
                available=False,
                return_pct=0.0,
                volume_delta=0,
                sample_count=0,
                reason=f"Unsupported interval {interval_sec}s",
            )
        state = self._by_symbol.get(symbol)
        if state is None or len(state.ticks) < 2:
            return MicroMomentumMetrics(
                interval_sec=interval_sec,
                available=False,
                return_pct=0.0,
                volume_delta=0,
                sample_count=len(state.ticks) if state else 0,
                reason="Insufficient tick history",
            )

        ticks = list(state.ticks)
        latest = ticks[-1]
        cutoff = latest.timestamp - timedelta(seconds=interval_sec)

        # Require an actual observation near/before the cutoff; do not extrapolate 1m into 1s!
        anchor: TickRecord | None = None
        in_window: list[TickRecord] = []
        for t in ticks:
            if t.timestamp <= cutoff:
                anchor = t
            if t.timestamp >= cutoff:
                in_window.append(t)

        if anchor is None:
            return MicroMomentumMetrics(
                interval_sec=interval_sec,
                available=False,
                return_pct=0.0,
                volume_delta=0,
                sample_count=len(in_window),
                reason="History shorter than requested interval",
            )

        # If gap between anchor and latest is > 3x interval, tick resolution is too coarse
        actual_span = (latest.timestamp - anchor.timestamp).total_seconds()
        if actual_span > max(interval_sec * 3.0, 5.0):
            return MicroMomentumMetrics(
                interval_sec=interval_sec,
                available=False,
                return_pct=0.0,
                volume_delta=0,
                sample_count=len(in_window),
                reason=f"Tick spacing ({actual_span:.1f}s) too coarse for {interval_sec}s precision",
            )

        ret_pct = ((latest.ltp - anchor.ltp) / anchor.ltp) * 100.0 if anchor.ltp > 0 else 0.0
        vol_delta = max(0, latest.volume - anchor.volume)
        return MicroMomentumMetrics(
            interval_sec=interval_sec,
            available=True,
            return_pct=round(ret_pct, 4),
            volume_delta=vol_delta,
            sample_count=len(in_window),
        )

    def compute_intraday_volatility_pct(self, symbol: str) -> float:
        state = self._by_symbol.get(symbol)
        if state is None:
            return 0.0
        q = state.latest_quote
        if q.low <= 0 or q.ltp <= 0:
            return 0.0
        return round(((q.high - q.low) / q.ltp) * 100.0, 4)

    def compute_all_micro_intervals(self, symbol: str) -> dict[int, MicroMomentumMetrics]:
        return {sec: self.compute_micro_momentum(symbol, sec) for sec in SUPPORTED_MICRO_INTERVALS_SEC}

    def compute_spread_dynamics(self, symbol: str, window_ticks: int = 5) -> SpreadDynamicsMetrics:
        """Track spread compression, mid-price drift, and top-of-book depth stability."""
        state = self._by_symbol.get(symbol)
        if state is None or not state.ticks:
            return SpreadDynamicsMetrics(
                available=False,
                current_spread_inr=0.0,
                current_spread_pct=0.0,
                prev_spread_inr=0.0,
                avg_recent_spread_inr=0.0,
                spread_narrowing=False,
                mid_drift_pct=0.0,
                min_bbo_qty=0,
                depth_deteriorating=False,
                volume_delta=0,
                sample_count=0,
            )
        ticks = list(state.ticks)[-max(2, window_ticks):]
        latest = ticks[-1]
        cur_spread = max(0.0, round(latest.best_ask - latest.best_bid, 4))
        cur_mid = (latest.best_bid + latest.best_ask) / 2.0 if (latest.best_bid > 0 and latest.best_ask > 0) else latest.ltp
        cur_min_qty = min(latest.bid_qty, latest.ask_qty)

        if len(ticks) < 2:
            return SpreadDynamicsMetrics(
                available=False,
                current_spread_inr=cur_spread,
                current_spread_pct=latest.spread_pct,
                prev_spread_inr=cur_spread,
                avg_recent_spread_inr=cur_spread,
                spread_narrowing=False,
                mid_drift_pct=0.0,
                min_bbo_qty=cur_min_qty,
                depth_deteriorating=False,
                volume_delta=0,
                sample_count=1,
            )

        prev = ticks[-2]
        anchor = ticks[0]
        prev_spread = max(0.0, round(prev.best_ask - prev.best_bid, 4))
        recent_spreads = [max(0.0, t.best_ask - t.best_bid) for t in ticks[:-1]]
        avg_recent = round(sum(recent_spreads) / len(recent_spreads), 4)
        anchor_mid = (anchor.best_bid + anchor.best_ask) / 2.0 if (anchor.best_bid > 0 and anchor.best_ask > 0) else anchor.ltp
        mid_drift_pct = round(((cur_mid - anchor_mid) / anchor_mid) * 100.0, 4) if anchor_mid > 0 else 0.0
        avg_prev_depth = sum(min(t.bid_qty, t.ask_qty) for t in ticks[:-1]) / len(ticks[:-1])
        spread_narrowing = (prev_spread > 0 and cur_spread < prev_spread * 0.85) or (
            avg_recent > 0 and cur_spread < avg_recent * 0.80
        )
        depth_deteriorating = avg_prev_depth > 0 and cur_min_qty < avg_prev_depth * 0.40
        vol_delta = max(0, latest.volume - anchor.volume)

        return SpreadDynamicsMetrics(
            available=True,
            current_spread_inr=cur_spread,
            current_spread_pct=latest.spread_pct,
            prev_spread_inr=prev_spread,
            avg_recent_spread_inr=avg_recent,
            spread_narrowing=spread_narrowing,
            mid_drift_pct=mid_drift_pct,
            min_bbo_qty=cur_min_qty,
            depth_deteriorating=depth_deteriorating,
            volume_delta=vol_delta,
            sample_count=len(ticks),
        )
