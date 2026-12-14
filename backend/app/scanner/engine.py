"""Dynamic NSE stock scanner with liquidity, market-cap, circuit, and spread filtering."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.broker.simulator_feed import UniverseInstrumentMeta
from app.core.config import ScannerSettings
from app.core.types import IST, MarketQuote, is_nse_market_hours, utc_now
from app.market_data.hub import MarketDataHub


@dataclass
class ScannedStock:
    symbol: str
    instrument_token: int
    sector: str
    ltp: float
    best_bid: float
    best_ask: float
    spread: float
    spread_pct: float
    volume: int
    relative_volume: float
    avg_daily_turnover_cr: float
    market_cap_cr: float
    top5_depth_value_inr: float
    intraday_volatility_pct: float
    liquidity_score: float
    momentum_pct: float
    composite_rank_score: float
    passed_filters: bool
    day_change_pct: float = 0.0
    mover_tag: str = "NORMAL"
    rejection_reasons: list[str] = field(default_factory=list)


class NSEStockScanner:
    """Filters and ranks NSE equity instruments without favoring low nominal price."""

    def __init__(self, settings: ScannerSettings, market_hub: MarketDataHub) -> None:
        self._settings = settings
        self._market_hub = market_hub
        self._metadata: dict[str, UniverseInstrumentMeta] = {}

    @property
    def settings(self) -> ScannerSettings:
        return self._settings

    def update_settings(self, settings: ScannerSettings) -> None:
        self._settings = settings

    def register_universe(self, items: list[UniverseInstrumentMeta]) -> None:
        for item in items:
            self._metadata[item.symbol] = item

    def get_sector(self, symbol: str) -> str:
        meta = self._metadata.get(symbol)
        return meta.sector if meta else "GENERAL"

    def scan(self, quotes: list[MarketQuote]) -> tuple[list[ScannedStock], list[ScannedStock]]:
        """Evaluate all quotes and return (selected_top_n, all_evaluated)."""
        evaluated: list[ScannedStock] = []
        eligible: list[ScannedStock] = []

        for q in quotes:
            meta = self._metadata.get(q.symbol)
            if meta is None:
                continue
            item = self._evaluate_single(q, meta)
            evaluated.append(item)
            if item.passed_filters:
                eligible.append(item)

        eligible.sort(key=lambda s: s.composite_rank_score, reverse=True)
        selected = eligible[: self._settings.top_n_stocks]
        return selected, evaluated

    def _evaluate_single(self, q: MarketQuote, meta: UniverseInstrumentMeta) -> ScannedStock:
        reasons: list[str] = []
        cfg = self._settings

        if meta.is_suspended:
            reasons.append("Suspended security")
        if meta.is_restricted or meta.series.upper() in {s.upper() for s in cfg.excluded_series}:
            reasons.append(f"Restricted series ({meta.series})")

        if not (cfg.min_price <= q.ltp <= cfg.max_price):
            reasons.append(f"Price ₹{q.ltp:.2f} outside ₹{cfg.min_price:.0f}-₹{cfg.max_price:.0f}")

        if meta.market_cap_cr < cfg.min_market_cap_cr:
            reasons.append(f"Market cap ₹{meta.market_cap_cr:.1f}Cr < ₹{cfg.min_market_cap_cr:.0f}Cr")

        if meta.avg_daily_turnover_cr < cfg.min_avg_daily_turnover_cr:
            reasons.append(
                f"Avg turnover ₹{meta.avg_daily_turnover_cr:.2f}Cr < ₹{cfg.min_avg_daily_turnover_cr:.0f}Cr"
            )

        if meta.avg_daily_volume < cfg.min_avg_daily_volume:
            reasons.append(f"Avg volume {meta.avg_daily_volume} < {cfg.min_avg_daily_volume}")

        # Relative volume against expected NSE session run-rate
        session_frac = 0.35
        if not q.is_synthetic and is_nse_market_hours():
            now_ist = utc_now().astimezone(IST)
            elapsed_mins = max(1, (now_ist.hour * 60 + now_ist.minute) - (9 * 60 + 15))
            session_frac = min(1.0, max(0.12, elapsed_mins / 375.0))
        baseline_vol = max(1.0, meta.avg_daily_volume * session_frac)
        relative_volume = round(q.volume / baseline_vol, 2)
        if relative_volume < cfg.min_relative_volume:
            reasons.append(f"Relative volume {relative_volume:.2f}x < {cfg.min_relative_volume:.2f}x")

        if not q.bids or not q.asks or q.best_bid <= 0 or q.best_ask <= 0:
            reasons.append("Missing two-sided order book")

        if q.spread_pct > cfg.max_spread_pct:
            reasons.append(f"Abnormal spread {q.spread_pct:.3f}% > {cfg.max_spread_pct:.3f}%")

        top5_bid_val = sum(lvl.price * lvl.quantity for lvl in q.bids[:5])
        top5_ask_val = sum(lvl.price * lvl.quantity for lvl in q.asks[:5])
        top5_depth_value_inr = min(top5_bid_val, top5_ask_val)
        if top5_depth_value_inr < cfg.min_top5_depth_value_inr:
            reasons.append(
                f"Insufficient depth ₹{top5_depth_value_inr:,.0f} < ₹{cfg.min_top5_depth_value_inr:,.0f}"
            )

        # Circuit limit proximity check
        if q.upper_circuit_limit and q.upper_circuit_limit > 0:
            dist_upper = ((q.upper_circuit_limit - q.ltp) / q.upper_circuit_limit) * 100.0
            if dist_upper < cfg.min_circuit_distance_pct:
                reasons.append(f"Near upper circuit ({dist_upper:.2f}%)")
        if q.lower_circuit_limit and q.lower_circuit_limit > 0:
            dist_lower = ((q.ltp - q.lower_circuit_limit) / q.ltp) * 100.0
            if dist_lower < cfg.min_circuit_distance_pct:
                reasons.append(f"Near lower circuit ({dist_lower:.2f}%)")

        intraday_vol_pct = self._market_hub.compute_intraday_volatility_pct(q.symbol)
        momentum_30s = self._market_hub.compute_micro_momentum(q.symbol, 30)
        momentum_pct = momentum_30s.return_pct if momentum_30s.available else (
            ((q.ltp - q.open) / q.open) * 100.0 if q.open > 0 else 0.0
        )

        # Liquidity score (0-100): tight spread, deep order book, high traded value & volume
        spread_score = max(0.0, 100.0 * (1.0 - (q.spread_pct / max(cfg.max_spread_pct, 0.01))))
        depth_score = min(100.0, (top5_depth_value_inr / 1_000_000.0) * 100.0)
        turnover_score = min(100.0, (meta.avg_daily_turnover_cr / 250.0) * 100.0)
        rel_vol_score = min(100.0, (relative_volume / 3.0) * 100.0)
        liquidity_score = round(
            0.35 * spread_score + 0.30 * depth_score + 0.20 * turnover_score + 0.15 * rel_vol_score,
            2,
        )

        day_change_pct = round(((q.ltp - q.close) / q.close) * 100.0, 2) if q.close > 0 else 0.0
        mover_tag = "TOP_GAINER" if day_change_pct >= 1.25 else ("TOP_LOSER" if day_change_pct <= -1.25 else "NORMAL")

        # Composite ranking score prioritizes high-liquidity Top Gainers & Top Losers with real volume (never nominal low-price bias!)
        mcap_score = min(100.0, (meta.market_cap_cr / 100_000.0) * 100.0)
        vol_sweet_spot = max(0.0, 100.0 - abs(intraday_vol_pct - 1.5) * 20.0)
        mom_score = min(100.0, abs(momentum_pct) * 40.0)
        mover_score = min(100.0, abs(day_change_pct) * 28.0)
        mover_bonus = 8.0 if mover_tag != "NORMAL" else 0.0
        composite = round(
            min(
                100.0,
                0.32 * liquidity_score
                + 0.20 * rel_vol_score
                + 0.10 * mcap_score
                + 0.13 * vol_sweet_spot
                + 0.25 * max(mom_score, mover_score)
                + mover_bonus,
            ),
            2,
        )

        return ScannedStock(
            symbol=q.symbol,
            instrument_token=q.instrument_token,
            sector=meta.sector,
            ltp=q.ltp,
            best_bid=q.best_bid,
            best_ask=q.best_ask,
            spread=round(q.spread, 4),
            spread_pct=round(q.spread_pct, 4),
            volume=q.volume,
            relative_volume=relative_volume,
            avg_daily_turnover_cr=meta.avg_daily_turnover_cr,
            market_cap_cr=meta.market_cap_cr,
            top5_depth_value_inr=round(top5_depth_value_inr, 2),
            intraday_volatility_pct=intraday_vol_pct,
            liquidity_score=liquidity_score,
            momentum_pct=round(momentum_pct, 4),
            composite_rank_score=composite,
            passed_filters=len(reasons) == 0,
            day_change_pct=day_change_pct,
            mover_tag=mover_tag,
            rejection_reasons=reasons,
        )
