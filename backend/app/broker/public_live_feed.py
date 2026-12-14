"""Public live NSE quote adapter (Yahoo Finance .NS fallback) when Kite Connect is not authenticated."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from app.broker.kite_client import KiteBrokerClient
from app.broker.simulator_feed import UniverseInstrumentMeta
from app.core.logging import get_logger
from app.core.types import IST, DepthLevel, MarketQuote, utc_now

logger = get_logger(__name__)

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}.NS?interval=1m&range=1d"


class PublicLiveNSEFeed:
    """Fetches real-time / near-real-time NSE equity prices from public market endpoints for Paper mode."""

    def __init__(
        self,
        universe: list[UniverseInstrumentMeta],
        min_refresh_sec: float = 0.25,
        max_symbols: int = 50,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._meta_by_symbol: dict[str, UniverseInstrumentMeta] = {m.symbol: m for m in universe}
        self._min_refresh_sec = min_refresh_sec
        self._max_symbols = max_symbols
        self._external_client = client
        self._pooled_client: httpx.AsyncClient | None = None
        self._mover_client: httpx.AsyncClient | None = None
        self._last_poll_mono: float = 0.0
        self._offline_until_mono: float = 0.0
        self._last_quotes: list[MarketQuote] = []
        self._quotes_by_symbol: dict[str, MarketQuote] = {}
        self._last_ingested_poll_mono: float = 0.0
        self._bg_refresh_task: asyncio.Task[list[MarketQuote]] | None = None
        self._mover_task: asyncio.Task[list[str]] | None = None
        self._priority_movers: list[str] = []
        self._last_mover_sweep_mono: float = 0.0

    def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._pooled_client is None or self._pooled_client.is_closed:
            self._pooled_client = httpx.AsyncClient(
                timeout=2.5,
                headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache", "Pragma": "no-cache"},
                limits=httpx.Limits(max_connections=48, max_keepalive_connections=48),
            )
        return self._pooled_client

    def _get_mover_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._mover_client is None or self._mover_client.is_closed:
            self._mover_client = httpx.AsyncClient(
                timeout=2.5,
                headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"},
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=16),
            )
        return self._mover_client

    async def close(self) -> None:
        if self._bg_refresh_task is not None and not self._bg_refresh_task.done():
            self._bg_refresh_task.cancel()
            try:
                await self._bg_refresh_task
            except asyncio.CancelledError:
                pass
            self._bg_refresh_task = None
        if self._mover_task is not None and not self._mover_task.done():
            self._mover_task.cancel()
            try:
                await self._mover_task
            except asyncio.CancelledError:
                pass
            self._mover_task = None
        if self._pooled_client is not None and not self._pooled_client.is_closed:
            await self._pooled_client.aclose()
            self._pooled_client = None
        if self._mover_client is not None and not self._mover_client.is_closed:
            await self._mover_client.aclose()
            self._mover_client = None

    def update_universe(self, universe: list[UniverseInstrumentMeta]) -> None:
        self._meta_by_symbol = {m.symbol: m for m in universe}

    async def discover_top_movers(
        self,
        min_price: float = 20.0,
        max_price: float = 500.0,
        min_volume: int = 150_000,
        max_candidates: int = 260,
    ) -> list[str]:
        """Sweep Nifty500/liquid NSE equities to discover today's highest-momentum Top Gainers & Top Losers."""
        now_mono = time.monotonic()
        if now_mono < self._offline_until_mono:
            return list(self._priority_movers)

        candidates = [
            m
            for m in self._meta_by_symbol.values()
            if not m.is_restricted
            and not m.is_suspended
            and m.series == "EQ"
            and m.sector != "GENERAL"
            and m.instrument_token != 999001
        ]
        # Prefer stocks likely in target price tier first, then fill up to max_candidates
        in_band = [m for m in candidates if min_price <= m.base_price <= max_price]
        others = [m for m in candidates if not (min_price <= m.base_price <= max_price)]
        sweep_list = (in_band + others)[:max_candidates]
        if not sweep_list:
            return []

        client = self._get_mover_client()
        sem = asyncio.Semaphore(8)
        scored: list[tuple[str, float, int]] = []

        async def _probe(meta_info: UniverseInstrumentMeta) -> None:
            async with sem:
                try:
                    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{meta_info.symbol}.NS?interval=5m&range=1d"
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        return
                    meta = resp.json()["chart"]["result"][0]["meta"]
                    px = float(meta.get("regularMarketPrice") or 0.0)
                    prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or 0.0)
                    vol = int(meta.get("regularMarketVolume") or 0)
                    if px <= 0 or prev <= 0 or not (min_price <= px <= max_price) or vol < min_volume:
                        return
                    chg_pct = ((px - prev) / prev) * 100.0
                    # Exclude extreme >= 12% circuit-bound spikes
                    if abs(chg_pct) >= 12.0:
                        return
                    scored.append((meta_info.symbol, chg_pct, vol))
                except Exception:
                    return

        await asyncio.gather(*[_probe(m) for m in sweep_list])
        self._last_mover_sweep_mono = time.monotonic()
        if not scored:
            return list(self._priority_movers)

        gainers = sorted([x for x in scored if x[1] >= 0.5], key=lambda x: (x[1], x[2]), reverse=True)[:15]
        losers = sorted([x for x in scored if x[1] <= -0.5], key=lambda x: (x[1], -x[2]))[:15]

        interleaved: list[str] = []
        for idx in range(max(len(gainers), len(losers))):
            if idx < len(gainers):
                interleaved.append(gainers[idx][0])
            if idx < len(losers):
                interleaved.append(losers[idx][0])

        if interleaved:
            self._priority_movers = interleaved
            logger.info(
                "Updated NSE Top Gainers & Losers priority list",
                top_gainers=[f"{s}({c:+.2f}%)" for s, c, _ in gainers[:5]],
                top_losers=[f"{s}({c:+.2f}%)" for s, c, _ in losers[:5]],
            )
        return list(self._priority_movers)

    def select_watch_symbols(self, extra_symbols: list[str] | None = None) -> list[str]:
        """Prioritize open positions + today's Top Gainers & Top Losers + top liquid NSE equities."""
        eligible = [
            m
            for m in self._meta_by_symbol.values()
            if not m.is_restricted
            and not m.is_suspended
            and m.series == "EQ"
            and m.instrument_token < 900_000  # curated liquid Nifty/NSE benchmarks with verified tokens
        ]
        if len(eligible) < self._max_symbols:
            secondary = [
                m
                for m in self._meta_by_symbol.values()
                if not m.is_restricted
                and not m.is_suspended
                and m.series == "EQ"
                and m.instrument_token >= 900_000
                and 20.0 <= m.base_price <= 500.0
                and m.market_cap_cr >= 500.0
            ]
            secondary.sort(key=lambda m: m.avg_daily_turnover_cr, reverse=True)
            eligible.extend(secondary[: max(0, self._max_symbols - len(eligible))])

        eligible.sort(key=lambda m: m.avg_daily_turnover_cr, reverse=True)
        chosen: list[str] = []
        seen: set[str] = set()
        for sym in list(extra_symbols or []) + self._priority_movers:
            if sym in self._meta_by_symbol and sym not in seen:
                chosen.append(sym)
                seen.add(sym)
                if len(chosen) >= self._max_symbols:
                    return chosen
        for m in eligible:
            if len(chosen) >= self._max_symbols:
                break
            if m.symbol not in seen:
                chosen.append(m.symbol)
                seen.add(m.symbol)
        return chosen

    def has_unconsumed_fresh_batch(self) -> bool:
        """True if _last_quotes holds a freshly polled HTTP batch not yet marked ingested."""
        return bool(self._last_quotes) and self._last_poll_mono > self._last_ingested_poll_mono

    def mark_batch_consumed(self) -> None:
        self._last_ingested_poll_mono = self._last_poll_mono

    async def get_quotes_nonblocking(
        self, extra_symbols: list[str] | None = None, now_utc: datetime | None = None
    ) -> tuple[list[MarketQuote], bool]:
        """Return (quotes, newly_fetched). Awaits first poll; refreshes in background afterwards."""
        if not self._last_quotes:
            quotes = await self.fetch_live_quotes(extra_symbols=extra_symbols, now_utc=now_utc)
            if quotes:
                self.mark_batch_consumed()
                return quotes, True
            return [], False

        now_mono = time.monotonic()
        if (
            (now_mono - self._last_mover_sweep_mono) >= 90.0
            and now_mono >= self._offline_until_mono
            and (self._mover_task is None or self._mover_task.done())
        ):
            self._mover_task = asyncio.create_task(self.discover_top_movers(), name="discover_top_movers")
        if (
            (now_mono - self._last_poll_mono) >= self._min_refresh_sec
            and now_mono >= self._offline_until_mono
            and (self._bg_refresh_task is None or self._bg_refresh_task.done())
        ):
            self._bg_refresh_task = asyncio.create_task(
                self.fetch_live_quotes(extra_symbols=extra_symbols, now_utc=now_utc),
                name="public_nse_refresh",
            )

        is_new = self.has_unconsumed_fresh_batch()
        if is_new:
            self.mark_batch_consumed()
        return list(self._last_quotes), is_new

    async def fetch_live_quotes(
        self, extra_symbols: list[str] | None = None, now_utc: datetime | None = None
    ) -> list[MarketQuote]:
        """Fetch live NSE quotes concurrently; uses short cache and returns empty when market/network unavailable."""
        now_mono = time.monotonic()
        if now_mono < self._offline_until_mono:
            return []
        if self._last_quotes and (now_mono - self._last_poll_mono) < self._min_refresh_sec:
            return list(self._last_quotes)

        symbols = self.select_watch_symbols(extra_symbols=extra_symbols)
        if not symbols:
            return []

        sem = asyncio.Semaphore(32)
        quotes: list[MarketQuote] = []
        now_ref = now_utc or utc_now()

        cache_bust = int(time.time() * 1000)

        async def _fetch_one(client: httpx.AsyncClient, sym: str) -> MarketQuote | None:
            meta_info = self._meta_by_symbol[sym]
            async with sem:
                try:
                    url = f"{YAHOO_CHART_URL.format(symbol=sym)}&_={cache_bust}"
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        return None
                    payload = resp.json()
                    return self._parse_chart_payload(sym, meta_info, payload, now_ref)
                except Exception:
                    return None

        client = self._get_client()
        results = await asyncio.gather(*[_fetch_one(client, s) for s in symbols])

        quotes = [q for q in results if q is not None]
        self._last_poll_mono = time.monotonic()

        if quotes:
            for q in quotes:
                self._quotes_by_symbol[q.symbol] = q
            # Keep active watch order without dropping transiently timed-out symbols
            ordered = [self._quotes_by_symbol[s] for s in symbols if s in self._quotes_by_symbol]
            for extra_sym, extra_q in self._quotes_by_symbol.items():
                if extra_sym not in symbols:
                    ordered.append(extra_q)
            self._last_quotes = ordered
            return list(ordered)

        # Back off briefly if external network is blocked/offline (or exchange holiday stale timestamps)
        if not self._last_quotes:
            self._offline_until_mono = self._last_poll_mono + 15.0
        return []

    @staticmethod
    def _parse_chart_payload(
        symbol: str,
        meta_info: UniverseInstrumentMeta,
        payload: dict[str, Any],
        now_utc: datetime,
    ) -> MarketQuote | None:
        chart = payload.get("chart") or {}
        results = chart.get("result") or []
        if not results:
            return None
        res = results[0]
        meta = res.get("meta") or {}

        ltp_raw = meta.get("regularMarketPrice")
        if ltp_raw is None or float(ltp_raw) <= 0.0:
            return None
        ltp = round(float(ltp_raw), 2)

        market_time_raw = meta.get("regularMarketTime")
        if market_time_raw:
            quote_dt = datetime.fromtimestamp(int(market_time_raw), tz=timezone.utc)
            # Reject prior-session / NSE-holiday stale snapshots
            if quote_dt.astimezone(IST).date() != now_utc.astimezone(IST).date():
                return None
            if (now_utc - quote_dt).total_seconds() > 1800:
                return None
        else:
            quote_dt = now_utc

        prev_close = float(meta.get("chartPreviousClose") or meta.get("previousClose") or ltp)
        day_high = float(meta.get("regularMarketDayHigh") or ltp)
        day_low = float(meta.get("regularMarketDayLow") or ltp)
        volume = int(meta.get("regularMarketVolume") or 0)

        indicators = (res.get("indicators") or {}).get("quote") or []
        bar_dict = indicators[0] if indicators else {}
        opens = bar_dict.get("open") or []
        highs = bar_dict.get("high") or []
        lows = bar_dict.get("low") or []
        closes = bar_dict.get("close") or []
        vols = bar_dict.get("volume") or []

        open_px = next((float(o) for o in opens if o is not None and o > 0), prev_close)
        pv_sum = 0.0
        v_sum = 0.0
        valid_closes: list[float] = []
        valid_bars: list[tuple[float, float, float]] = []
        non_zero_vols: list[int] = []
        for h, l, c, o, v in zip(highs, lows, closes, opens, vols):
            if c is None or c <= 0:
                continue
            c_val = float(c)
            h_val = float(h or c_val)
            l_val = float(l or c_val)
            valid_closes.append(c_val)
            valid_bars.append((h_val, l_val, c_val))
            bar_v = int(v or 0)
            if bar_v > 0:
                non_zero_vols.append(bar_v)
            typical = (h_val + l_val + c_val) / 3.0
            if bar_v > 0:
                pv_sum += typical * bar_v
                v_sum += bar_v

        vwap = round(pv_sum / v_sum, 2) if v_sum > 0 else ltp

        ret_1m = round(((ltp - valid_closes[-2]) / valid_closes[-2]) * 100.0, 4) if len(valid_closes) >= 2 else None
        ret_3m = round(((ltp - valid_closes[-4]) / valid_closes[-4]) * 100.0, 4) if len(valid_closes) >= 4 else None
        ret_5m = round(((ltp - valid_closes[-6]) / valid_closes[-6]) * 100.0, 4) if len(valid_closes) >= 6 else None

        # Quantitative 1-minute technicals: EMA9, EMA21, RSI14, ATR14%, 15-min ORB, Bar Volume Ratio
        series_with_ltp = valid_closes[:-1] + [ltp] if valid_closes else []
        ema_9 = PublicLiveNSEFeed._compute_ema(series_with_ltp, 9)
        ema_21 = PublicLiveNSEFeed._compute_ema(series_with_ltp, 21)
        rsi_14 = PublicLiveNSEFeed._compute_rsi(series_with_ltp, 14)
        atr_14_pct = PublicLiveNSEFeed._compute_atr_pct(valid_bars, ltp, 14)
        orb_high = round(max(b[0] for b in valid_bars[:15]), 2) if len(valid_bars) >= 16 else None
        orb_low = round(min(b[1] for b in valid_bars[:15]), 2) if len(valid_bars) >= 16 else None
        bar_vol_ratio: float | None = None
        if len(non_zero_vols) >= 7:
            latest_full_vol = max(non_zero_vols[-1], non_zero_vols[-2])
            baseline = sum(non_zero_vols[-22:-2]) / max(1, len(non_zero_vols[-22:-2]))
            if baseline > 0:
                bar_vol_ratio = round(latest_full_vol / baseline, 2)

        # Derive realistic paper-mode NSE BBO from the most recent completed 1m candle's actual micro-range
        # (valid_bars[-1] is often the 0-range currently-forming bar on Yahoo; use valid_bars[-2] when available)
        tick = meta_info.tick_size or 0.05
        ltp_tick = KiteBrokerClient.round_to_tick(ltp, tick)
        ref_bar = valid_bars[-2] if len(valid_bars) >= 2 else (valid_bars[-1] if valid_bars else None)
        latest_bar_hl_pct = ((ref_bar[0] - ref_bar[1]) / ltp) * 100.0 if (ref_bar is not None and ltp > 0) else 0.0
        eff_vol_pct = max(latest_bar_hl_pct, atr_14_pct or 0.0)
        # Quiet bars stay at tight 1-tick spread (cost gate cleanly holds); active bars reflect wider L2 liquidity gaps
        if eff_vol_pct >= 0.16:
            eff_spread_pct = min(0.24, max(0.16, eff_vol_pct * 0.65))
            spread_ticks = max(2, round(((eff_spread_pct / 100.0) * ltp_tick) / tick))
        else:
            spread_ticks = 1
        half_ticks = spread_ticks // 2
        best_bid = KiteBrokerClient.round_to_tick(max(tick, ltp_tick - max(1, half_ticks) * tick), tick)
        best_ask = KiteBrokerClient.round_to_tick(best_bid + spread_ticks * tick, tick)
        if best_ask < ltp_tick:
            best_ask = KiteBrokerClient.round_to_tick(ltp_tick + tick, tick)
            best_bid = KiteBrokerClient.round_to_tick(max(tick, best_ask - spread_ticks * tick), tick)

        avg_bar_vol = (
            sum(non_zero_vols[-3:]) // len(non_zero_vols[-3:]) if non_zero_vols else max(1000, volume // 120)
        )
        base_qty = max(400, min(100_000, max(400, avg_bar_vol // 10)))

        bids: list[DepthLevel] = []
        asks: list[DepthLevel] = []
        for lvl in range(5):
            b_px = KiteBrokerClient.round_to_tick(max(tick, best_bid - lvl * tick), tick)
            a_px = KiteBrokerClient.round_to_tick(best_ask + lvl * tick, tick)
            lvl_qty = max(100, int(base_qty * (1.0 + 0.15 * lvl)))
            bids.append(DepthLevel(price=b_px, quantity=lvl_qty, orders=3 + lvl))
            asks.append(DepthLevel(price=a_px, quantity=lvl_qty, orders=3 + lvl))

        return MarketQuote(
            instrument_token=meta_info.instrument_token,
            symbol=symbol,
            exchange="NSE",
            timestamp=quote_dt,
            ltp=ltp,
            open=round(open_px, 2),
            high=round(max(day_high, ltp), 2),
            low=round(min(day_low, ltp), 2),
            close=round(prev_close, 2),
            volume=max(0, volume),
            average_price=vwap,
            total_buy_quantity=sum(d.quantity for d in bids) * 4,
            total_sell_quantity=sum(d.quantity for d in asks) * 4,
            lower_circuit_limit=round(prev_close * 0.80, 2),
            upper_circuit_limit=round(prev_close * 1.20, 2),
            bids=bids,
            asks=asks,
            is_synthetic=False,
            has_l2_depth=False,
            intraday_ret_1m_pct=ret_1m,
            intraday_ret_3m_pct=ret_3m,
            intraday_ret_5m_pct=ret_5m,
            ema_9=ema_9,
            ema_21=ema_21,
            rsi_14=rsi_14,
            atr_14_pct=atr_14_pct,
            orb_high=orb_high,
            orb_low=orb_low,
            bar_vol_ratio=bar_vol_ratio,
        )

    @staticmethod
    def _compute_ema(values: list[float], period: int) -> float | None:
        if len(values) < period:
            return None
        k = 2.0 / (period + 1)
        ema = sum(values[:period]) / period
        for val in values[period:]:
            ema = (val * k) + (ema * (1.0 - k))
        return round(ema, 3)

    @staticmethod
    def _compute_rsi(values: list[float], period: int = 14) -> float | None:
        if len(values) < period + 1:
            return None
        deltas = [values[i] - values[i - 1] for i in range(1, len(values))]
        gains = [max(0.0, d) for d in deltas[:period]]
        losses = [max(0.0, -d) for d in deltas[:period]]
        avg_gain = sum(gains) / period
        avg_loss = sum(losses) / period
        for d in deltas[period:]:
            avg_gain = (avg_gain * (period - 1) + max(0.0, d)) / period
            avg_loss = (avg_loss * (period - 1) + max(0.0, -d)) / period
        if avg_loss == 0.0:
            return 100.0
        rs = avg_gain / avg_loss
        return round(100.0 - (100.0 / (1.0 + rs)), 2)

    @staticmethod
    def _compute_atr_pct(bars: list[tuple[float, float, float]], ltp: float, period: int = 14) -> float | None:
        if len(bars) < period + 1 or ltp <= 0:
            return None
        trs: list[float] = []
        for i in range(1, len(bars)):
            h, l, _ = bars[i]
            prev_c = bars[i - 1][2]
            trs.append(max(h - l, abs(h - prev_c), abs(l - prev_c)))
        recent_trs = trs[-period:]
        if not recent_trs:
            return None
        atr = sum(recent_trs) / len(recent_trs)
        return round((atr / ltp) * 100.0, 4)
