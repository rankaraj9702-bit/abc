"""Shared domain enums and immutable value objects used across all modules."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field

IST = timezone(timedelta(hours=5, minutes=30))


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def is_nse_market_hours(now_utc: datetime | None = None) -> bool:
    """Return True during NSE regular cash equity market hours (Mon-Fri 09:15-15:30 IST)."""
    now_ist = (now_utc or utc_now()).astimezone(IST)
    if now_ist.weekday() >= 5:
        return False
    hm = (now_ist.hour, now_ist.minute)
    return (9, 15) <= hm <= (15, 30)


class TradingMode(str, Enum):
    """Independent system operating modes. System ALWAYS boots into PAPER."""

    OBSERVATION = "observation"
    PAPER = "paper"
    LIVE = "live"


class EngineState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    LOCKED_OUT = "locked_out"
    EMERGENCY_STOP = "emergency_stop"


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class ProductType(str, Enum):
    MIS = "MIS"  # Intraday equity
    CNC = "CNC"  # Cash & Carry delivery


class OrderType(str, Enum):
    LIMIT = "LIMIT"
    MARKET = "MARKET"


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    OPEN = "OPEN"
    PARTIAL = "PARTIAL"
    COMPLETE = "COMPLETE"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    TIMED_OUT = "TIMED_OUT"


class SignalAction(str, Enum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


class ExitReason(str, Enum):
    NET_PROFIT_TARGET = "net_profit_target"
    STOP_LOSS = "stop_loss"
    TRAILING_STOP = "trailing_stop"
    MAX_HOLDING_DURATION = "max_holding_duration"
    EOD_SQUAREOFF = "eod_squareoff"
    EMERGENCY_EXIT = "emergency_exit"
    MAX_ADVERSE_MOVE = "max_adverse_move"
    LIQUIDITY_DETERIORATION = "liquidity_deterioration"
    MANUAL = "manual"


class DepthLevel(BaseModel):
    price: float = Field(ge=0.0)
    quantity: int = Field(ge=0)
    orders: int = Field(default=0, ge=0)


class MarketQuote(BaseModel):
    """Normalized Level-1 / Level-5 market snapshot for an NSE equity."""

    instrument_token: int
    symbol: str
    exchange: str = "NSE"
    timestamp: datetime = Field(default_factory=utc_now)
    ltp: float = Field(gt=0.0)
    open: float = Field(default=0.0, ge=0.0)
    high: float = Field(default=0.0, ge=0.0)
    low: float = Field(default=0.0, ge=0.0)
    close: float = Field(default=0.0, ge=0.0)
    volume: int = Field(default=0, ge=0)
    average_price: float = Field(default=0.0, ge=0.0)
    total_buy_quantity: int = Field(default=0, ge=0)
    total_sell_quantity: int = Field(default=0, ge=0)
    lower_circuit_limit: Optional[float] = None
    upper_circuit_limit: Optional[float] = None
    bids: list[DepthLevel] = Field(default_factory=list)
    asks: list[DepthLevel] = Field(default_factory=list)
    is_synthetic: bool = False
    has_l2_depth: bool = True
    intraday_ret_1m_pct: Optional[float] = None
    intraday_ret_3m_pct: Optional[float] = None
    intraday_ret_5m_pct: Optional[float] = None
    ema_9: Optional[float] = None
    ema_21: Optional[float] = None
    rsi_14: Optional[float] = None
    atr_14_pct: Optional[float] = None
    orb_high: Optional[float] = None
    orb_low: Optional[float] = None
    bar_vol_ratio: Optional[float] = None

    @property
    def best_bid(self) -> float:
        return self.bids[0].price if self.bids else self.ltp

    @property
    def best_ask(self) -> float:
        return self.asks[0].price if self.asks else self.ltp

    @property
    def best_bid_qty(self) -> int:
        return self.bids[0].quantity if self.bids else 0

    @property
    def best_ask_qty(self) -> int:
        return self.asks[0].quantity if self.asks else 0

    @property
    def spread(self) -> float:
        if not self.bids or not self.asks:
            return 0.0
        return max(0.0, self.best_ask - self.best_bid)

    @property
    def spread_pct(self) -> float:
        mid = self.mid_price
        if mid <= 0:
            return 0.0
        return (self.spread / mid) * 100.0

    @property
    def mid_price(self) -> float:
        if self.bids and self.asks:
            return (self.best_bid + self.best_ask) / 2.0
        return self.ltp

    @property
    def top5_bid_qty(self) -> int:
        return sum(level.quantity for level in self.bids[:5])

    @property
    def top5_ask_qty(self) -> int:
        return sum(level.quantity for level in self.asks[:5])
