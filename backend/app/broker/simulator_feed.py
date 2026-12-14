"""Synthetic NSE market universe & order-book tick simulator for offline Observation/Paper testing."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from app.core.types import DepthLevel, MarketQuote, utc_now


@dataclass
class UniverseInstrumentMeta:
    instrument_token: int
    symbol: str
    name: str
    sector: str
    base_price: float
    market_cap_cr: float
    avg_daily_volume: int
    avg_daily_turnover_cr: float
    series: str = "EQ"
    tick_size: float = 0.05
    is_restricted: bool = False
    is_suspended: bool = False


# Curated representative NSE universe spanning liquid ₹20–₹500 equities and edge/filter cases
DEFAULT_NSE_UNIVERSE: list[UniverseInstrumentMeta] = [
    UniverseInstrumentMeta(738561, "TATASTEEL", "Tata Steel Ltd", "METALS", 152.40, 190200.0, 38500000, 586.7),
    UniverseInstrumentMeta(2953217, "FEDERALBNK", "Federal Bank Ltd", "BANKING", 198.60, 48600.0, 11200000, 222.4),
    UniverseInstrumentMeta(3677697, "IDFCFIRSTB", "IDFC First Bank Ltd", "BANKING", 68.45, 50100.0, 29400000, 201.2),
    UniverseInstrumentMeta(4267265, "SAIL", "Steel Authority of India", "METALS", 118.90, 49100.0, 21500000, 255.6),
    UniverseInstrumentMeta(3001089, "JSWENERGY", "JSW Energy Ltd", "POWER", 482.10, 84200.0, 3400000, 163.9),
    UniverseInstrumentMeta(3465729, "NHPC", "NHPC Ltd", "POWER", 86.75, 87100.0, 24100000, 209.0),
    UniverseInstrumentMeta(3861249, "BEL", "Bharat Electronics Ltd", "DEFENCE", 294.30, 215000.0, 18900000, 556.2),
    UniverseInstrumentMeta(134657, "BPCL", "Bharat Petroleum Corp", "ENERGY", 312.50, 135600.0, 9600000, 300.0),
    UniverseInstrumentMeta(5215745, "ONGC", "Oil & Natural Gas Corp", "ENERGY", 264.80, 333100.0, 16200000, 428.9),
    UniverseInstrumentMeta(2815745, "NTPC", "NTPC Ltd", "POWER", 378.20, 366700.0, 12800000, 484.1),
    UniverseInstrumentMeta(1207553, "GAIL", "GAIL (India) Ltd", "ENERGY", 204.50, 134400.0, 14700000, 300.6),
    UniverseInstrumentMeta(1850625, "PNB", "Punjab National Bank", "BANKING", 104.25, 119800.0, 28900000, 301.2),
    UniverseInstrumentMeta(2714625, "BANKBARODA", "Bank of Baroda", "BANKING", 248.70, 128600.0, 11400000, 283.5),
    UniverseInstrumentMeta(1793, "BHEL", "Bharat Heavy Electricals", "INDUSTRIALS", 236.90, 82500.0, 15600000, 369.5),
    UniverseInstrumentMeta(4598529, "RECLTD", "REC Ltd", "FINANCIALS", 468.40, 123400.0, 6200000, 290.4),
    UniverseInstrumentMeta(2977281, "IOC", "Indian Oil Corp Ltd", "ENERGY", 141.30, 199500.0, 19300000, 272.7),
    UniverseInstrumentMeta(119553, "ASHOKLEY", "Ashok Leyland Ltd", "AUTO", 224.60, 65900.0, 9800000, 220.1),
    UniverseInstrumentMeta(3637249, "NMDC", "NMDC Ltd", "METALS", 67.80, 59600.0, 22100000, 149.8),
    # Edge/filter cases that scanner MUST exclude:
    UniverseInstrumentMeta(999001, "ILLIQUIDMICRO", "Illiquid Microcap", "GENERAL", 42.00, 210.0, 15000, 0.06),
    UniverseInstrumentMeta(999002, "PENNYSTOCK", "Low Price Penny", "GENERAL", 11.50, 620.0, 950000, 1.09),
    UniverseInstrumentMeta(999003, "HIGHPRICED", "High Price Bluechip", "IT", 3420.00, 1240000.0, 2500000, 855.0),
    UniverseInstrumentMeta(999004, "RESTRICTEDBE", "Restricted T2T Stock", "GENERAL", 130.00, 1500.0, 800000, 10.4, series="BE", is_restricted=True),
]


def get_full_nse_universe() -> list[UniverseInstrumentMeta]:
    """Return full NSE equity universe (2,600+ stocks when CSV master is present)."""
    from app.broker.nse_master import load_full_nse_universe

    return load_full_nse_universe(DEFAULT_NSE_UNIVERSE)


class MarketSimulatorFeed:
    """Generates realistic Level-5 NSE order books with bid-ask spreads, volume surges, and microstructure noise."""

    def __init__(self, universe: list[UniverseInstrumentMeta] | None = None, seed: int = 42) -> None:
        self._rng = random.Random(seed)
        self._universe = universe or DEFAULT_NSE_UNIVERSE
        self._state: dict[str, dict[str, float]] = {}
        self._tick_step = 0
        for meta in self._universe:
            rel_vol_bias = self._rng.uniform(1.1, 2.4)
            self._state[meta.symbol] = {
                "ltp": meta.base_price,
                "open": meta.base_price,
                "high": meta.base_price * 1.004,
                "low": meta.base_price * 0.996,
                "close": meta.base_price * 0.998,
                "volume": float(int(meta.avg_daily_volume * 0.35 * rel_vol_bias)),
                "rel_vol_bias": rel_vol_bias,
                "imbalance_bias": self._rng.uniform(-0.45, 0.55),
            }

    @property
    def universe(self) -> list[UniverseInstrumentMeta]:
        return self._universe

    @staticmethod
    def _round_tick(price: float, tick_size: float = 0.05) -> float:
        return round(round(price / tick_size) * tick_size, 2)

    def next_batch(self) -> list[MarketQuote]:
        self._tick_step += 1
        now = utc_now()
        quotes: list[MarketQuote] = []

        for meta in self._universe:
            st = self._state[meta.symbol]
            # Realistic intraday order-flow regime (~100s persistence matching OBI pressure) + tick noise
            wave = math.sin(self._tick_step * 0.06 + (meta.instrument_token % 17))
            shock = self._rng.gauss(0.0, 0.0003)
            drift = 0.00035 * wave + shock
            new_ltp = self._round_tick(max(meta.tick_size, st["ltp"] * (1.0 + drift)), meta.tick_size)
            st["ltp"] = new_ltp
            st["high"] = max(st["high"], new_ltp)
            st["low"] = min(st["low"], new_ltp)

            # Illiquid / low-turnover stocks get wider spread & thin depth so scanner/profitability rejects them
            is_illiquid = meta.symbol == "ILLIQUIDMICRO" or meta.avg_daily_turnover_cr < 5.0
            spread_ticks = self._rng.randint(8, 16) if is_illiquid else (1 if meta.avg_daily_turnover_cr > 50.0 else self._rng.choice([1, 2, 3]))
            half_spread = (spread_ticks * meta.tick_size) / 2.0
            best_bid = self._round_tick(max(meta.tick_size, new_ltp - half_spread), meta.tick_size)
            best_ask = self._round_tick(best_bid + spread_ticks * meta.tick_size, meta.tick_size)

            base_qty = 45 if is_illiquid else int(max(150, (meta.avg_daily_volume / 3000) * st["rel_vol_bias"]))
            imb = max(-0.75, min(0.75, 0.55 * wave + 0.2 * st["imbalance_bias"] + self._rng.uniform(-0.12, 0.12)))
            bid_mult = 1.0 + max(0.0, imb)
            ask_mult = 1.0 + max(0.0, -imb)

            bids = [
                DepthLevel(
                    price=self._round_tick(best_bid - i * meta.tick_size, meta.tick_size),
                    quantity=max(10, int(base_qty * bid_mult * (1.0 + 0.25 * i) * self._rng.uniform(0.7, 1.3))),
                    orders=self._rng.randint(2, 18),
                )
                for i in range(5)
            ]
            asks = [
                DepthLevel(
                    price=self._round_tick(best_ask + i * meta.tick_size, meta.tick_size),
                    quantity=max(10, int(base_qty * ask_mult * (1.0 + 0.25 * i) * self._rng.uniform(0.7, 1.3))),
                    orders=self._rng.randint(2, 18),
                )
                for i in range(5)
            ]

            vol_inc = int(max(10, (meta.avg_daily_volume / 1800) * st["rel_vol_bias"] * self._rng.uniform(0.6, 2.1)))
            st["volume"] += vol_inc

            quotes.append(
                MarketQuote(
                    instrument_token=meta.instrument_token,
                    symbol=meta.symbol,
                    timestamp=now,
                    ltp=new_ltp,
                    open=st["open"],
                    high=st["high"],
                    low=st["low"],
                    close=st["close"],
                    volume=int(st["volume"]),
                    average_price=round((st["high"] + st["low"] + new_ltp) / 3.0, 2),
                    total_buy_quantity=sum(b.quantity for b in bids) * 4,
                    total_sell_quantity=sum(a.quantity for a in asks) * 4,
                    lower_circuit_limit=round(st["close"] * 0.80, 2),
                    upper_circuit_limit=round(st["close"] * 1.20, 2),
                    bids=bids,
                    asks=asks,
                    is_synthetic=True,
                )
            )
        return quotes
