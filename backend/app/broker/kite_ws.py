"""KiteTicker WebSocket manager with reconnection and 5-level depth normalization."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from app.core.logging import get_logger
from app.core.types import DepthLevel, MarketQuote, utc_now

logger = get_logger(__name__)

# KiteTicker allows at most 3000 instruments per WebSocket connection.
MAX_KITE_WS_SUBSCRIPTIONS = 3000
IST = timezone(timedelta(hours=5, minutes=30))


class KiteWebSocketManager:
    """Bridges pykiteconnect's threaded KiteTicker callbacks into an asyncio loop."""

    def __init__(
        self,
        api_key: str,
        access_token: str,
        token_symbol_map: dict[int, str],
        on_quote: Callable[[MarketQuote], Awaitable[None]],
    ) -> None:
        self._api_key = api_key
        self._access_token = access_token
        self._token_symbol_map = dict(token_symbol_map)
        self._on_quote = on_quote
        self._ticker: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._connected: bool = False
        self._subscribed_tokens: list[int] = []

    @property
    def is_connected(self) -> bool:
        return self._connected

    def update_symbol_map(self, mapping: dict[int, str]) -> None:
        self._token_symbol_map.update(mapping)

    def start(self, tokens: list[int]) -> None:
        from kiteconnect import KiteTicker

        self._loop = asyncio.get_running_loop()
        limited_tokens = list(dict.fromkeys(tokens))[:MAX_KITE_WS_SUBSCRIPTIONS]
        self._subscribed_tokens = limited_tokens
        self._ticker = KiteTicker(self._api_key, self._access_token)

        def on_connect(ws: Any, _response: Any) -> None:
            self._connected = True
            if self._subscribed_tokens:
                ws.subscribe(self._subscribed_tokens)
                ws.set_mode(ws.MODE_FULL, self._subscribed_tokens)
            logger.info("KiteTicker WebSocket connected", subscriptions=len(self._subscribed_tokens))

        def on_close(_ws: Any, code: int, reason: str) -> None:
            self._connected = False
            logger.warning("KiteTicker WebSocket closed", code=code, reason=reason)

        def on_error(_ws: Any, code: int, reason: str) -> None:
            logger.error("KiteTicker WebSocket error", code=code, reason=reason)

        def on_ticks(_ws: Any, ticks: list[dict[str, Any]]) -> None:
            if self._loop is None or self._loop.is_closed():
                return
            normalized: list[MarketQuote] = []
            for tick in ticks:
                quote = self._normalize_tick(tick)
                if quote is not None:
                    normalized.append(quote)
            if not normalized:
                return

            async def _dispatch(batch: list[MarketQuote]) -> None:
                for q in batch:
                    await self._on_quote(q)

            asyncio.run_coroutine_threadsafe(_dispatch(normalized), self._loop)

        self._ticker.on_connect = on_connect
        self._ticker.on_close = on_close
        self._ticker.on_error = on_error
        self._ticker.on_ticks = on_ticks
        self._ticker.connect(threaded=True)

    def update_subscriptions(self, tokens: list[int]) -> None:
        limited = list(dict.fromkeys(tokens))[:MAX_KITE_WS_SUBSCRIPTIONS]
        if self._ticker is None or not self._connected:
            self._subscribed_tokens = limited
            return
        to_unsub = [t for t in self._subscribed_tokens if t not in limited]
        to_sub = [t for t in limited if t not in self._subscribed_tokens]
        if to_unsub:
            self._ticker.unsubscribe(to_unsub)
        if to_sub:
            self._ticker.subscribe(to_sub)
            self._ticker.set_mode(self._ticker.MODE_FULL, to_sub)
        self._subscribed_tokens = limited

    def stop(self) -> None:
        if self._ticker is not None:
            try:
                self._ticker.close()
            except Exception as exc:
                logger.warning("Error closing KiteTicker", error=str(exc))
        self._connected = False

    def _normalize_tick(self, tick: dict[str, Any]) -> MarketQuote | None:
        token = int(tick.get("instrument_token", 0))
        ltp = float(tick.get("last_price", 0.0))
        if token <= 0 or ltp <= 0:
            return None
        symbol = self._token_symbol_map.get(token, f"TOKEN_{token}")
        depth = tick.get("depth") or {}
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
        ohlc = tick.get("ohlc") or {}
        raw_ts = tick.get("exchange_timestamp")
        if isinstance(raw_ts, datetime):
            ts = raw_ts.replace(tzinfo=IST).astimezone(timezone.utc) if raw_ts.tzinfo is None else raw_ts.astimezone(timezone.utc)
        else:
            ts = utc_now()
        return MarketQuote(
            instrument_token=token,
            symbol=symbol,
            timestamp=ts,
            ltp=ltp,
            open=float(ohlc.get("open", ltp)),
            high=float(ohlc.get("high", ltp)),
            low=float(ohlc.get("low", ltp)),
            close=float(ohlc.get("close", ltp)),
            volume=int(tick.get("volume_traded", tick.get("volume", 0))),
            average_price=float(tick.get("average_traded_price", ltp)),
            total_buy_quantity=int(tick.get("total_buy_quantity", 0)),
            total_sell_quantity=int(tick.get("total_sell_quantity", 0)),
            bids=bids,
            asks=asks,
            is_synthetic=False,
        )
