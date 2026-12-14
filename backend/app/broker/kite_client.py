"""Rate-limited Zerodha Kite Connect v3 REST integration."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from app.core.config import Settings
from app.core.logging import get_logger
from app.core.types import DepthLevel, MarketQuote, OrderSide, OrderType, ProductType, utc_now

logger = get_logger(__name__)


@dataclass
class TokenBucketRateLimiter:
    """Simple async rate limiter to respect Zerodha Kite Connect API limits."""

    rate_per_sec: float = 3.0
    capacity: float = 3.0
    _tokens: float = field(init=False)
    _last_refill: float = field(init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    def __post_init__(self) -> None:
        self._tokens = self.capacity
        self._last_refill = time.monotonic()

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_refill
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate_per_sec)
            self._last_refill = now
            if self._tokens < 1.0:
                wait_for = (1.0 - self._tokens) / self.rate_per_sec
                await asyncio.sleep(wait_for)
                self._tokens = 0.0
                self._last_refill = time.monotonic()
            else:
                self._tokens -= 1.0


class KiteBrokerClient:
    """Production wrapper over official pykiteconnect with strict credential hygiene."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._kite: Any = None
        self._access_token: str = settings.kite_access_token.get_secret_value()
        self._connected: bool = False
        self._last_error: str = ""
        self._last_sync_at: Optional[datetime] = None
        self._rate_limiter = TokenBucketRateLimiter(rate_per_sec=3.0, capacity=5.0)
        self._load_cached_token()

    @property
    def is_configured(self) -> bool:
        key = self._settings.kite_api_key.strip()
        secret = self._settings.kite_api_secret.get_secret_value().strip()
        return bool(key and secret and not key.startswith("your_") and not secret.startswith("your_"))

    @property
    def access_token(self) -> str:
        return self._access_token

    @property
    def is_connected(self) -> bool:
        return self._connected and bool(self._access_token)

    async def get_profile(self) -> dict[str, Any]:
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        return dict(await asyncio.to_thread(kite.profile))

    @property
    def last_error(self) -> str:
        return self._last_error

    def _ensure_sdk(self) -> Any:
        if self._kite is not None:
            return self._kite
        if not self.is_configured:
            raise RuntimeError(
                "KITE_API_KEY and KITE_API_SECRET must be set to real Zerodha credentials in .env."
            )
        try:
            from kiteconnect import KiteConnect
        except ImportError as exc:
            raise RuntimeError("kiteconnect package is not installed.") from exc

        self._kite = KiteConnect(api_key=self._settings.kite_api_key)
        if self._access_token:
            self._kite.set_access_token(self._access_token)
        return self._kite

    def update_settings(self, settings: Settings) -> None:
        self._settings = settings
        self._kite = None
        token_env = settings.kite_access_token.get_secret_value()
        if token_env:
            self._access_token = token_env

    def _load_cached_token(self) -> None:
        if self._access_token:
            return
        token_path: Path = self._settings.kite_token_file
        if not token_path.exists():
            return
        try:
            data = json.loads(token_path.read_text(encoding="utf-8"))
            cached_date = data.get("date")
            today_str = utc_now().strftime("%Y-%m-%d")
            # Kite access tokens expire daily around 06:00 IST.
            if cached_date == today_str and data.get("access_token"):
                self._access_token = str(data["access_token"])
        except Exception as exc:
            logger.warning("Failed to load cached Kite token", error=str(exc))

    def _save_cached_token(self, access_token: str) -> None:
        token_path: Path = self._settings.kite_token_file
        token_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "date": utc_now().strftime("%Y-%m-%d"),
            "access_token": access_token,
            "updated_at": utc_now().isoformat(),
        }
        token_path.write_text(json.dumps(payload), encoding="utf-8")

    def get_login_url(self) -> str:
        kite = self._ensure_sdk()
        return str(kite.login_url())

    async def complete_login(self, request_token: str) -> dict[str, Any]:
        """Exchange one-time request_token for daily access_token."""
        api_secret = self._settings.kite_api_secret.get_secret_value()
        if not api_secret:
            raise RuntimeError("KITE_API_SECRET is not configured.")
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        session_data = await asyncio.to_thread(kite.generate_session, request_token, api_secret=api_secret)
        token = str(session_data["access_token"])
        self._access_token = token
        kite.set_access_token(token)
        self._save_cached_token(token)
        self._connected = True
        self._last_error = ""
        logger.info("Kite Connect session established", user_id=session_data.get("user_id", "unknown"))
        return {
            "user_id": session_data.get("user_id"),
            "user_name": session_data.get("user_name"),
            "broker": session_data.get("broker", "ZERODHA"),
            "connected": True,
        }

    async def verify_connection(self) -> bool:
        if not self._access_token or not self._settings.kite_api_key:
            self._connected = False
            return False
        try:
            kite = self._ensure_sdk()
            await self._rate_limiter.acquire()
            await asyncio.to_thread(kite.profile)
            self._connected = True
            self._last_error = ""
            return True
        except Exception as exc:
            self._connected = False
            self._last_error = str(exc)
            logger.error("Kite connection check failed", error=str(exc))
            return False

    async def fetch_nse_instruments(self) -> list[dict[str, Any]]:
        """Download and normalize NSE equity instruments from Kite master."""
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        raw = await asyncio.to_thread(kite.instruments, "NSE")
        self._last_sync_at = utc_now()
        equities: list[dict[str, Any]] = []
        for item in raw:
            if item.get("instrument_type") != "EQ":
                continue
            equities.append(
                {
                    "instrument_token": int(item["instrument_token"]),
                    "exchange_token": int(item.get("exchange_token") or 0),
                    "tradingsymbol": str(item["tradingsymbol"]),
                    "name": str(item.get("name") or item["tradingsymbol"]),
                    "exchange": "NSE",
                    "segment": str(item.get("segment") or "NSE"),
                    "instrument_type": "EQ",
                    "tick_size": float(item.get("tick_size") or 0.05),
                    "lot_size": int(item.get("lot_size") or 1),
                }
            )
        return equities

    async def fetch_quotes(self, symbols: list[str]) -> dict[str, MarketQuote]:
        """Fetch Level-1 + 5-level depth quotes via Kite quote API (batched <= 500)."""
        if not symbols:
            return {}
        kite = self._ensure_sdk()
        prefixed = [s if s.startswith("NSE:") else f"NSE:{s}" for s in symbols[:500]]
        await self._rate_limiter.acquire()
        raw = await asyncio.to_thread(kite.quote, prefixed)
        quotes: dict[str, MarketQuote] = {}
        for key, q in raw.items():
            sym = key.split(":", 1)[-1]
            depth = q.get("depth") or {}
            bids = [
                DepthLevel(
                    price=float(lvl.get("price", 0.0)),
                    quantity=int(lvl.get("quantity", 0)),
                    orders=int(lvl.get("orders", 0)),
                )
                for lvl in depth.get("buy", [])
                if float(lvl.get("price", 0.0)) > 0
            ]
            asks = [
                DepthLevel(
                    price=float(lvl.get("price", 0.0)),
                    quantity=int(lvl.get("quantity", 0)),
                    orders=int(lvl.get("orders", 0)),
                )
                for lvl in depth.get("sell", [])
                if float(lvl.get("price", 0.0)) > 0
            ]
            ohlc = q.get("ohlc") or {}
            quotes[sym] = MarketQuote(
                instrument_token=int(q.get("instrument_token", 0)),
                symbol=sym,
                ltp=float(q.get("last_price", 0.0)),
                open=float(ohlc.get("open", 0.0)),
                high=float(ohlc.get("high", 0.0)),
                low=float(ohlc.get("low", 0.0)),
                close=float(ohlc.get("close", 0.0)),
                volume=int(q.get("volume", 0)),
                average_price=float(q.get("average_price", 0.0)),
                total_buy_quantity=int(q.get("buy_quantity", 0)),
                total_sell_quantity=int(q.get("sell_quantity", 0)),
                lower_circuit_limit=q.get("lower_circuit_limit"),
                upper_circuit_limit=q.get("upper_circuit_limit"),
                bids=bids,
                asks=asks,
                is_synthetic=False,
            )
        return quotes

    async def get_available_equity_margin(self) -> float:
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        margins = await asyncio.to_thread(kite.margins, "equity")
        available = margins.get("available") or {}
        return float(available.get("live_balance", available.get("cash", 0.0)))

    @staticmethod
    def round_to_tick(price: float, tick_size: float = 0.05) -> float:
        if tick_size <= 0:
            return round(price, 2)
        return round(round(price / tick_size) * tick_size, 2)

    async def place_order(
        self,
        symbol: str,
        side: OrderSide,
        quantity: int,
        order_type: OrderType,
        price: float | None = None,
        product: ProductType = ProductType.MIS,
        tag: str | None = None,
    ) -> str:
        if quantity <= 0:
            raise ValueError("Order quantity must be positive.")
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        params: dict[str, Any] = {
            "variety": kite.VARIETY_REGULAR,
            "exchange": kite.EXCHANGE_NSE,
            "tradingsymbol": symbol,
            "transaction_type": side.value,
            "quantity": quantity,
            "product": product.value,
            "order_type": order_type.value,
            "validity": kite.VALIDITY_DAY,
        }
        if order_type == OrderType.LIMIT and price is not None:
            params["price"] = self.round_to_tick(price)
        if tag:
            params["tag"] = tag[:20]
        order_id = await asyncio.to_thread(kite.place_order, **params)
        return str(order_id)

    async def modify_order(
        self, broker_order_id: str, quantity: int | None = None, price: float | None = None
    ) -> str:
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        params: dict[str, Any] = {
            "variety": kite.VARIETY_REGULAR,
            "order_id": broker_order_id,
        }
        if quantity is not None:
            params["quantity"] = quantity
        if price is not None:
            params["price"] = self.round_to_tick(price)
        res = await asyncio.to_thread(kite.modify_order, **params)
        return str(res)

    async def cancel_order(self, broker_order_id: str) -> str:
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        res = await asyncio.to_thread(
            kite.cancel_order, variety=kite.VARIETY_REGULAR, order_id=broker_order_id
        )
        return str(res)

    async def get_orders(self) -> list[dict[str, Any]]:
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        return list(await asyncio.to_thread(kite.orders))

    async def get_order_history(self, broker_order_id: str) -> list[dict[str, Any]]:
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        return list(await asyncio.to_thread(kite.order_history, broker_order_id))

    async def get_trades(self) -> list[dict[str, Any]]:
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        return list(await asyncio.to_thread(kite.trades))

    async def get_positions(self) -> dict[str, Any]:
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        return dict(await asyncio.to_thread(kite.positions))

    async def get_holdings(self) -> list[dict[str, Any]]:
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        return list(await asyncio.to_thread(kite.holdings))

    async def fetch_historical_candles(
        self,
        instrument_token: int,
        from_dt: datetime,
        to_dt: datetime,
        interval: str = "minute",
    ) -> list[dict[str, Any]]:
        kite = self._ensure_sdk()
        await self._rate_limiter.acquire()
        return list(
            await asyncio.to_thread(
                kite.historical_data,
                instrument_token,
                from_dt,
                to_dt,
                interval,
            )
        )
