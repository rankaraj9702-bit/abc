"""Main Trading Engine Orchestrator coordinating feed, scanner, strategy, fees, risk, execution, and exits."""

from __future__ import annotations

import asyncio
import hmac
import time
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any, Optional

from app.backtesting.engine import BacktestConfig, BacktestEngine, generate_synthetic_historical_bars
from app.broker.kite_client import KiteBrokerClient
from app.broker.kite_ws import KiteWebSocketManager
from app.broker.public_live_feed import PublicLiveNSEFeed
from app.broker.simulator_feed import (
    DEFAULT_NSE_UNIVERSE,
    MarketSimulatorFeed,
    UniverseInstrumentMeta,
    get_full_nse_universe,
)
from app.core.config import (
    ExitSettings,
    FeeAndProfitSettings,
    RiskSettings,
    ScannerSettings,
    Settings,
    get_settings,
)
from app.core.events import EventBus
from app.core.logging import get_logger
from app.core.types import (
    EngineState,
    ExitReason,
    MarketQuote,
    OrderSide,
    OrderStatus,
    ProductType,
    SignalAction,
    TradingMode,
    is_nse_market_hours,
    utc_now,
)
from app.database.repository import TradingRepository
from app.database.session import get_db_session
from app.execution.engine import OrderExecutionEngine
from app.fees.calculator import CostBreakdown, NetProfitabilityCalculator
from app.market_data.hub import MarketDataHub
from app.portfolio.manager import PortfolioAndExitManager, is_in_eod_squareoff_window
from app.risk.engine import RiskManagementEngine
from app.scanner.engine import NSEStockScanner, ScannedStock
from app.strategies.engine import CompositeIntradayStrategy, StrategyConfig, StrategySignal

logger = get_logger(__name__)


class TradingOrchestrator:
    """Central runtime coordinator. Always initializes in PAPER mode and enforces cost + risk gates."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.event_bus = EventBus()

        # Safety invariant: never auto-start in LIVE mode
        self._mode: TradingMode = (
            settings.default_trading_mode
            if settings.default_trading_mode != TradingMode.LIVE
            else TradingMode.PAPER
        )
        self._live_authorized_at: Optional[datetime] = None

        self.kite_client = KiteBrokerClient(settings)
        self.market_hub = MarketDataHub(stale_threshold_sec=settings.market_data_stale_sec)
        full_universe = get_full_nse_universe()
        self.scanner = NSEStockScanner(settings.build_scanner_settings(), self.market_hub)
        self.scanner.register_universe(full_universe)
        self.strategy = CompositeIntradayStrategy(
            self.market_hub,
            StrategyConfig(
                target_return_pct=settings.default_profit_target_pct,
                stop_loss_pct=settings.default_stop_loss_pct,
            ),
        )
        self.fee_calculator = NetProfitabilityCalculator(settings.build_fee_settings())
        self.risk_engine = RiskManagementEngine(settings.build_risk_settings())
        self.portfolio = PortfolioAndExitManager(
            starting_capital=settings.starting_capital,
            exit_settings=settings.build_exit_settings(),
            fee_calculator=self.fee_calculator,
        )
        self.execution = OrderExecutionEngine(
            kite_client=self.kite_client,
            execution_timeout_sec=settings.order_execution_timeout_sec,
        )
        self.backtester = BacktestEngine(self.fee_calculator)
        self.sim_feed = MarketSimulatorFeed(full_universe)
        self.public_live_feed = PublicLiveNSEFeed(full_universe)
        self._kite_ws: KiteWebSocketManager | None = None

        self._loop_task: asyncio.Task[None] | None = None
        self._feed_loop_task: asyncio.Task[None] | None = None
        self._running: bool = False
        self._feed_running: bool = False
        self._active_feed_source: str = "NSE_SIMULATOR_FEED"
        self._last_ws_publish_mono: float = 0.0
        self._ws_publish_min_interval_sec: float = 0.25
        self._symbol_cooldown_until: dict[str, datetime] = {}
        self._symbol_cooldown_sec: float = 180.0
        self._latest_scanner_rows: list[dict[str, Any]] = []
        self._latest_signals: list[dict[str, Any]] = []
        self._latest_selected_count: int = 0
        self._synced_instrument_count: int = len(full_universe)
        self._kite_instruments_synced: bool = False
        self._live_demat_funds: Optional[float] = None
        self._token_symbol_map: dict[int, str] = {
            m.instrument_token: m.symbol for m in full_universe if m.instrument_token < 900000
        }

    @property
    def mode(self) -> TradingMode:
        return self._mode

    @property
    def is_running(self) -> bool:
        return self._running

    async def start_engine(self) -> None:
        if self._running:
            return
        if self.risk_engine.is_emergency_stopped:
            raise RuntimeError("Cannot start engine while Emergency Stop is active. Reset it first.")
        if self.risk_engine.is_daily_locked:
            raise RuntimeError("Cannot start engine: Daily loss / drawdown lockout is active.")
        if self.risk_engine.is_consecutive_loss_paused:
            raise RuntimeError(
                "Trading suspended after consecutive losses. Click 'Reset Risk Lock' before resuming."
            )
        self._running = True
        self.risk_engine.set_engine_state(EngineState.RUNNING)
        self._loop_task = asyncio.create_task(self._run_loop(), name="trading_engine_loop")
        logger.info("Trading engine started", mode=self._mode.value)

    async def stop_engine(self) -> None:
        self._running = False
        if self._loop_task is not None:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
            self._loop_task = None
        if not self.risk_engine.is_emergency_stopped:
            self.risk_engine.set_engine_state(EngineState.PAUSED)
        logger.info("Trading engine stopped")

    def start_market_feed_loop(self) -> None:
        """Keep market data feed, freshness, and scanner live even while trading is paused."""
        if self._feed_running and self._feed_loop_task is not None and not self._feed_loop_task.done():
            return
        self._feed_running = True
        self._feed_loop_task = asyncio.create_task(self._market_feed_loop(), name="market_feed_loop")
        if is_nse_market_hours() and self._mode != TradingMode.LIVE and not self.kite_client.is_connected:
            if self.public_live_feed._mover_task is None or self.public_live_feed._mover_task.done():
                self.public_live_feed._mover_task = asyncio.create_task(
                    self.public_live_feed.discover_top_movers(),
                    name="discover_top_movers_init",
                )

    async def stop_market_feed_loop(self) -> None:
        self._feed_running = False
        if self._feed_loop_task is not None:
            self._feed_loop_task.cancel()
            try:
                await self._feed_loop_task
            except asyncio.CancelledError:
                pass
            self._feed_loop_task = None
        await self.public_live_feed.close()

    async def _market_feed_loop(self) -> None:
        while self._feed_running:
            try:
                if not self._running:
                    await self.step_cycle(throttle_ws=True, execute_trades=False)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Background market feed refresh error", error=str(exc))
            await asyncio.sleep(
                max(0.05, self.settings.engine_cycle_interval_sec)
                if self._active_feed_source == "NSE_PUBLIC_LIVE"
                else 0.25
            )

    async def _close_all_open_positions(self, exit_reason: ExitReason) -> list[str]:
        """Exit every currently open position and record charges/P&L."""
        quotes_map = {q.symbol: q for q in self.market_hub.all_quotes()}
        closed_symbols: list[str] = []
        for pos in list(self.portfolio.open_positions):
            q = quotes_map.get(pos.symbol)
            fallback_px = q.ltp if q else pos.current_price
            order = await self.execution.execute_exit_order(
                mode=self._mode if self._mode != TradingMode.OBSERVATION else TradingMode.PAPER,
                symbol=pos.symbol,
                instrument_token=pos.instrument_token,
                position_side=pos.side,
                quantity=pos.quantity,
                quote=q,
                fallback_price=fallback_px,
            )
            fill_px = order.average_fill_price if order.filled_quantity > 0 else fallback_px
            trade = self.portfolio.close_position(pos.position_id, fill_px, exit_reason)
            self._symbol_cooldown_until[pos.symbol] = utc_now() + timedelta(seconds=self._symbol_cooldown_sec)
            self.risk_engine.record_trade_outcome(trade.net_pnl)
            await self._persist_closed_trade(trade)
            closed_symbols.append(pos.symbol)
        return closed_symbols

    async def square_off_all(self, pause_engine: bool = False) -> dict[str, Any]:
        """Square off all ongoing trades immediately without triggering emergency stop lockout."""
        if pause_engine and self._running:
            await self.stop_engine()
        closed_symbols = await self._close_all_open_positions(ExitReason.MANUAL)
        await self.event_bus.publish("state_update", self.dashboard_snapshot())
        logger.warning("Manual square-off completed", positions_closed=len(closed_symbols), symbols=closed_symbols)
        return {
            "squared_off": True,
            "positions_closed": len(closed_symbols),
            "closed_symbols": closed_symbols,
        }

    async def emergency_stop(self, reason: str = "Manual emergency stop pressed") -> dict[str, Any]:
        """Immediately halt new entries, trigger risk stop, and square off all open positions."""
        self._running = False
        if self._loop_task is not None:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
            self._loop_task = None

        evt = self.risk_engine.trigger_emergency_stop(reason)
        closed_symbols = await self._close_all_open_positions(ExitReason.EMERGENCY_EXIT)

        await self._persist_risk_event(evt.event_type, evt.severity, evt.message)
        await self.event_bus.publish("state_update", self.dashboard_snapshot())
        return {"emergency_stopped": True, "positions_closed": len(closed_symbols), "reason": reason}

    def reset_emergency_stop(self) -> None:
        self.risk_engine.reset_emergency_stop()

    def reset_risk_lock(self) -> None:
        self.risk_engine.reset_consecutive_loss_pause()

    async def sync_demat_funds(self) -> float:
        """Fetch live available Zerodha equity margin and cap deployed risk limits to real funds."""
        if not self.kite_client.is_connected:
            raise RuntimeError("Zerodha Kite Connect session is not authenticated.")
        funds = await self.kite_client.get_available_equity_margin()
        self._live_demat_funds = round(max(0.0, funds), 2)
        if self._mode == TradingMode.LIVE:
            self.portfolio.sync_live_funds(self._live_demat_funds)
            self.risk_engine.reconfigure_capital(
                starting_capital=max(1.0, self._live_demat_funds),
                reset_counters=False,
            )
        await self.event_bus.publish("state_update", self.dashboard_snapshot())
        return self._live_demat_funds

    async def set_paper_capital(
        self,
        starting_capital: float,
        max_capital_deployed: float | None = None,
        max_capital_per_trade: float | None = None,
        max_concurrent_positions: int | None = None,
        max_trades_per_day: int | None = None,
        reset_session: bool = True,
    ) -> dict[str, Any]:
        """Set or increase virtual available capital for paper trading."""
        if self._mode == TradingMode.LIVE:
            raise RuntimeError("Cannot edit virtual paper capital while in LIVE mode. Live mode uses Demat funds.")
        if reset_session:
            if self._running:
                raise RuntimeError("Pause the trading engine before resetting paper trading funds.")
            if self.portfolio.open_positions:
                raise RuntimeError("Close all open positions before resetting paper trading funds.")
        elif self.portfolio.open_positions and starting_capital < self.portfolio.starting_capital:
            raise RuntimeError("Close all open positions before decreasing paper trading funds.")

        self.portfolio.set_paper_capital(starting_capital, reset_session=reset_session)
        self.risk_engine.reconfigure_capital(
            starting_capital=starting_capital,
            max_capital_deployed=max_capital_deployed,
            max_capital_per_trade=max_capital_per_trade,
            max_concurrent_positions=max_concurrent_positions,
            max_trades_per_day=max_trades_per_day,
            reset_counters=reset_session,
        )
        await self.persist_configuration(
            "paper_capital",
            {
                "starting_capital": self.portfolio.starting_capital,
                "max_capital_deployed": self.risk_engine.settings.max_capital_deployed,
                "max_capital_per_trade": self.risk_engine.settings.max_capital_per_trade,
                "max_concurrent_positions": self.risk_engine.settings.max_concurrent_positions,
                "max_trades_per_day": self.risk_engine.settings.max_trades_per_day,
            },
        )
        snapshot = self.dashboard_snapshot()
        await self.event_bus.publish("state_update", snapshot)
        return {
            "starting_capital": self.portfolio.starting_capital,
            "available_capital": self.portfolio.available_capital,
            "max_capital_deployed": self.risk_engine.settings.max_capital_deployed,
            "max_capital_per_trade": self.risk_engine.settings.max_capital_per_trade,
            "max_concurrent_positions": self.risk_engine.settings.max_concurrent_positions,
            "max_trades_per_day": self.risk_engine.settings.max_trades_per_day,
            "max_exposure_per_stock": self.risk_engine.settings.max_exposure_per_stock,
            "max_sector_exposure": self.risk_engine.settings.max_sector_exposure,
        }

    def reload_env_settings(self) -> dict[str, Any]:
        get_settings.cache_clear()
        new_settings = get_settings()
        self.settings = new_settings
        self.kite_client.update_settings(new_settings)
        return {
            "kite_configured": self.kite_client.is_configured,
            "kite_connected": self.kite_client.is_connected,
        }

    async def switch_mode(
        self, target_mode: TradingMode, confirm_live: bool = False, passphrase: str = ""
    ) -> dict[str, Any]:
        """Safely switch modes. LIVE requires explicit authorization, passphrase, and verified Kite session."""
        if target_mode == TradingMode.LIVE:
            if not confirm_live:
                raise PermissionError("Explicit live trading confirmation acknowledgement is required.")
            expected = self.settings.live_trading_auth_passphrase.get_secret_value()
            if not passphrase or not hmac.compare_digest(passphrase, expected):
                raise PermissionError("Invalid LIVE trading authorization passphrase.")
            if self.portfolio.open_positions and self._mode != TradingMode.LIVE:
                raise PermissionError("Square off all open paper positions before switching to LIVE mode.")
            connected = await self.kite_client.verify_connection()
            if not connected:
                raise PermissionError("Cannot switch to LIVE: Zerodha Kite Connect session is not authenticated.")

            # Clear synthetic simulator ticks and isolate live ledger from paper trades
            self.market_hub.clear_synthetic()
            if self._mode != TradingMode.LIVE:
                self.portfolio._closed_trades = [
                    t for t in self.portfolio._closed_trades if t.mode == TradingMode.LIVE.value
                ]
                self.risk_engine.reset_daily_counters()

            self._live_authorized_at = utc_now()
            self._mode = target_mode
            if not self._kite_instruments_synced:
                try:
                    await self.sync_kite_instruments()
                except Exception as exc:
                    logger.warning("Pre-live instrument sync skipped", error=str(exc))
            await self.sync_demat_funds()
            await self.start_kite_streaming()
            await self.reconcile_live_state()
        else:
            self._live_authorized_at = None
            self._mode = target_mode
            if self.kite_client.is_connected and is_nse_market_hours():
                self.market_hub.clear_synthetic()
                await self.start_kite_streaming()
            else:
                self.stop_kite_streaming()

        logger.warning("Trading mode switched", mode=target_mode.value)
        await self.event_bus.publish("state_update", self.dashboard_snapshot())
        return {"mode": self._mode.value, "live_authorized_at": self._live_authorized_at}

    async def _on_live_quote(self, quote: MarketQuote) -> None:
        self.market_hub.ingest_quote(quote)

    async def sync_kite_instruments(self) -> dict[str, Any]:
        """Sync NSE EQ instrument tokens from Zerodha Kite Connect into scanner and database."""
        if not self.kite_client.is_connected:
            raise RuntimeError("Zerodha Kite Connect session is not authenticated.")
        instruments = await self.kite_client.fetch_nse_instruments()
        token_map: dict[int, str] = {}
        known_meta = {m.symbol: m for m in get_full_nse_universe()}
        registered: list[UniverseInstrumentMeta] = []

        for item in instruments:
            sym = item["tradingsymbol"]
            tok = int(item["instrument_token"])
            token_map[tok] = sym
            base = known_meta.get(sym)
            if base is not None:
                registered.append(
                    UniverseInstrumentMeta(
                        instrument_token=tok,
                        symbol=sym,
                        name=item.get("name", base.name),
                        sector=base.sector,
                        base_price=base.base_price,
                        market_cap_cr=base.market_cap_cr,
                        avg_daily_volume=base.avg_daily_volume,
                        avg_daily_turnover_cr=base.avg_daily_turnover_cr,
                        series=base.series,
                        tick_size=float(item.get("tick_size", 0.05)),
                        is_restricted=base.is_restricted,
                    )
                )
            else:
                registered.append(
                    UniverseInstrumentMeta(
                        instrument_token=tok,
                        symbol=sym,
                        name=item.get("name", sym),
                        sector="GENERAL",
                        base_price=100.0,
                        market_cap_cr=1000.0,
                        avg_daily_volume=500_000,
                        avg_daily_turnover_cr=15.0,
                        series="EQ",
                        tick_size=float(item.get("tick_size", 0.05)),
                    )
                )

        if registered:
            self.scanner.register_universe(registered)
            self.public_live_feed.update_universe(registered)
        self._token_symbol_map = token_map
        if self._kite_ws is not None:
            self._kite_ws.update_symbol_map(self._token_symbol_map)
        self._synced_instrument_count = len(instruments)
        self._kite_instruments_synced = True

        try:
            async with get_db_session() as session:
                repo = TradingRepository(session)
                for item in instruments[:500]:
                    await repo.upsert_instrument(item)
        except Exception as exc:
            logger.warning("Partial instrument DB sync warning", error=str(exc))

        return {"synced_nse_equities": len(instruments), "mapped_watchlist": len(registered)}

    async def bootstrap_live_connection(self) -> None:
        """Auto-verify cached/env Kite access token on startup and enable live stream during market hours."""
        if not self.kite_client.access_token or not self.kite_client.is_configured:
            return
        try:
            connected = await self.kite_client.verify_connection()
            if not connected:
                return
            try:
                await self.sync_kite_instruments()
                await self.sync_demat_funds()
            except Exception as exc:
                logger.warning("Startup Kite sync warning", error=str(exc))
            if self._mode == TradingMode.LIVE or is_nse_market_hours():
                self.market_hub.clear_synthetic()
                await self.start_kite_streaming()
        except Exception as exc:
            logger.warning("Startup Kite auto-connect skipped", error=str(exc))

    async def reconcile_live_state(self) -> dict[str, Any]:
        """Reconcile local open MIS positions against Zerodha Kite positions()."""
        if not self.kite_client.is_connected:
            return {"reconciled": False, "reason": "Kite not connected"}
        try:
            broker_pos = await self.execution.reconcile_live_positions()
        except Exception as exc:
            logger.warning("Position reconciliation failed", error=str(exc))
            return {"reconciled": False, "reason": str(exc)}

        local_pos: dict[str, int] = {}
        for p in self.portfolio.open_positions:
            signed_qty = p.quantity if p.side == OrderSide.BUY else -p.quantity
            local_pos[p.symbol] = local_pos.get(p.symbol, 0) + signed_qty

        mismatches: list[dict[str, Any]] = []
        for sym in set(broker_pos) | set(local_pos):
            b_qty = broker_pos.get(sym, 0)
            l_qty = local_pos.get(sym, 0)
            if b_qty != l_qty:
                mismatches.append({"symbol": sym, "broker_qty": b_qty, "local_qty": l_qty})
                self.risk_engine.record_event(
                    "POSITION_MISMATCH",
                    "CRITICAL",
                    f"Broker/local MIS mismatch on {sym}: Zerodha={b_qty}, Local={l_qty}",
                    sym,
                )
        return {"reconciled": len(mismatches) == 0, "mismatches": mismatches, "broker_positions": broker_pos}

    async def start_kite_streaming(self) -> bool:
        """Start KiteTicker WebSocket stream when authenticated."""
        if not self.kite_client.is_connected or not self.kite_client.access_token:
            return False
        if self._kite_ws is not None and self._kite_ws.is_connected:
            return True
        tokens = [
            tok
            for tok, sym in self._token_symbol_map.items()
            if tok < 900_000 or self._kite_instruments_synced
        ]
        # Prioritize liquid symbols from scanner metadata first (within Kite's 3,000 token WS cap)
        meta_by_sym = self.scanner._metadata
        tokens.sort(
            key=lambda t: meta_by_sym[self._token_symbol_map[t]].avg_daily_turnover_cr
            if self._token_symbol_map[t] in meta_by_sym
            else 0.0,
            reverse=True,
        )
        self._kite_ws = KiteWebSocketManager(
            api_key=self.settings.kite_api_key,
            access_token=self.kite_client.access_token,
            token_symbol_map=self._token_symbol_map,
            on_quote=self._on_live_quote,
        )
        try:
            self._kite_ws.start(tokens)
            return True
        except Exception as exc:
            logger.warning("Failed starting KiteTicker WebSocket, will use REST polling fallback", error=str(exc))
            return False

    def stop_kite_streaming(self) -> None:
        if self._kite_ws is not None:
            self._kite_ws.stop()
            self._kite_ws = None

    async def get_broker_account_summary(self) -> dict[str, Any]:
        """Return live Zerodha profile, equity margin, Demat holdings, and positions."""
        if not self.kite_client.is_connected:
            return {
                "connected": False,
                "configured": self.kite_client.is_configured,
                "available_equity_margin": None,
                "holdings": [],
                "positions": [],
                "synced_instruments": self._synced_instrument_count,
            }
        profile = await self.kite_client.get_profile()
        margin = await self.kite_client.get_available_equity_margin()
        self._live_demat_funds = round(max(0.0, margin), 2)
        holdings = await self.kite_client.get_holdings()
        positions = await self.kite_client.get_positions()
        return {
            "connected": True,
            "configured": self.kite_client.is_configured,
            "user_id": profile.get("user_id"),
            "user_name": profile.get("user_name"),
            "email": profile.get("email"),
            "broker": profile.get("broker", "ZERODHA"),
            "available_equity_margin": margin,
            "holdings": holdings,
            "positions": positions.get("net", []),
            "synced_instruments": self._synced_instrument_count,
        }

    async def _run_loop(self) -> None:
        while self._running:
            try:
                await self.step_cycle(throttle_ws=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Error in trading cycle", error=str(exc))
            await asyncio.sleep(self.settings.engine_cycle_interval_sec)

    async def step_cycle(self, throttle_ws: bool = False, execute_trades: bool = True) -> dict[str, Any]:
        """Execute a single deterministic tick -> scan -> strategy -> fee gate -> risk -> exit/entry cycle."""
        # 1. Ingest quotes (live Kite if connected, live public NSE in market hours, else simulator)
        quotes, skip_ingest = await self._acquire_quotes()
        if not skip_ingest:
            for q in quotes:
                self.market_hub.ingest_quote(q)

        quotes_map = {q.symbol: q for q in quotes}

        # 2. Check automatic exits for all open positions FIRST (capital preservation priority)
        pending_exits: list[Any] = []
        if execute_trades:
            pending_exits = self.portfolio.mark_to_market_and_check_exits(
                quotes_map,
                emergency_stop=self.risk_engine.is_emergency_stopped,
                max_loss_per_trade=self.risk_engine.settings.max_loss_per_trade,
                max_spread_pct=self.scanner.settings.max_spread_pct,
            )
            for pos, reason, fallback_px in pending_exits:
                exec_mode = self._mode if self._mode != TradingMode.OBSERVATION else TradingMode.PAPER
                exit_order = await self.execution.execute_exit_order(
                    mode=exec_mode,
                    symbol=pos.symbol,
                    instrument_token=pos.instrument_token,
                    position_side=pos.side,
                    quantity=pos.quantity,
                    quote=quotes_map.get(pos.symbol),
                    fallback_price=fallback_px,
                )
                if exit_order.filled_quantity > 0:
                    trade = self.portfolio.close_position(pos.position_id, exit_order.average_fill_price, reason)
                    self._symbol_cooldown_until[pos.symbol] = utc_now() + timedelta(seconds=self._symbol_cooldown_sec)
                    self.risk_engine.record_trade_outcome(trade.net_pnl)
                    await self._persist_closed_trade(trade)

            # Auto-halt engine loop if risk engine triggered consecutive-loss suspension or daily lockout
            if self._running and self.risk_engine.engine_state in (
                EngineState.PAUSED,
                EngineState.LOCKED_OUT,
                EngineState.EMERGENCY_STOP,
            ):
                self._running = False
                logger.warning(
                    "Trading engine auto-paused by Risk Management Engine",
                    risk_state=self.risk_engine.engine_state.value,
                )
        else:
            # Mark open positions to market for live unrealized P&L while paused without executing exits
            for pos in self.portfolio.open_positions:
                q = quotes_map.get(pos.symbol)
                if q is not None:
                    pos.current_price = q.best_bid if pos.side == OrderSide.BUY else q.best_ask

        # 3. Dynamic NSE Scanner
        selected, evaluated = self.scanner.scan(quotes)
        scanner_rows: list[dict[str, Any]] = []
        signals_summary: list[dict[str, Any]] = []

        selected_symbols = {s.symbol for s in selected}

        for item in evaluated:
            q = quotes_map[item.symbol]
            signal: StrategySignal | None = None
            cost_eval: CostBreakdown | None = None
            eligibility_status = "FILTERED_OUT"

            if item.symbol in selected_symbols:
                signal = self.strategy.evaluate(q, item)
                dynamics = self.market_hub.compute_spread_dynamics(item.symbol)
                eval_side = signal.action if signal.action != SignalAction.HOLD else SignalAction.BUY
                side_enum = OrderSide.BUY if eval_side == SignalAction.BUY else OrderSide.SELL
                est_entry = signal.entry_price if signal.action != SignalAction.HOLD else q.best_bid
                est_exit = (
                    signal.expected_exit_price
                    if signal.action != SignalAction.HOLD
                    else q.best_ask
                )
                stop_px = (
                    signal.stop_loss_price
                    if signal.action != SignalAction.HOLD
                    else round(est_entry * (1.0 - self.strategy._config.stop_loss_pct / 100.0), 2)
                )

                raw_qty = max(1, self.risk_engine.calculate_position_size(est_entry, stop_px))
                sized_qty = self.fee_calculator.cap_quantity_to_liquidity(
                    q, side_enum, raw_qty, passive_spread_capture=True
                )
                cost_eval = self.fee_calculator.evaluate_trade(
                    symbol=item.symbol,
                    side=side_enum,
                    quantity=sized_qty,
                    expected_entry_price=est_entry,
                    expected_exit_price=est_exit,
                    quote=q,
                    product=ProductType.MIS,
                    passive_spread_capture=True,
                )

                if signal.action == SignalAction.HOLD:
                    eligibility_status = "SIGNAL_HOLD"
                elif not cost_eval.eligible:
                    eligibility_status = "REJECTED_BY_COST_GATE"
                else:
                    eligibility_status = "ELIGIBLE"

                signals_summary.append(
                    {
                        "signal_id": signal.signal_id,
                        "symbol": signal.symbol,
                        "action": signal.action.value,
                        "confidence": signal.confidence,
                        "obi": signal.order_book_imbalance,
                        "estimated_net_profit": cost_eval.estimated_net_profit,
                        "eligible": signal.action != SignalAction.HOLD and cost_eval.eligible,
                        "reason": signal.reason
                        if cost_eval.eligible
                        else "; ".join(cost_eval.rejection_reasons),
                    }
                )

                # Attempt trade execution only when signal is directional, cost-eligible, not in EOD window, not in cooldown, and not already in symbol
                in_eod_cutoff = is_in_eod_squareoff_window(
                    self._mode.value, self.portfolio._exit_settings.eod_squareoff_time_ist
                )
                cooldown_until = self._symbol_cooldown_until.get(item.symbol)
                in_symbol_cooldown = cooldown_until is not None and utc_now() < cooldown_until
                if (
                    execute_trades
                    and not skip_ingest
                    and self._running
                    and not in_eod_cutoff
                    and not in_symbol_cooldown
                    and signal.action != SignalAction.HOLD
                    and cost_eval.eligible
                    and self._mode != TradingMode.OBSERVATION
                    and self.portfolio.get_open_position_for_symbol(item.symbol) is None
                ):
                    available_margin = self.portfolio.available_capital
                    if self._mode == TradingMode.LIVE and self.kite_client.is_connected:
                        try:
                            available_margin = await self.kite_client.get_available_equity_margin()
                            self._live_demat_funds = round(max(0.0, available_margin), 2)
                            self.portfolio.sync_live_funds(self._live_demat_funds)
                        except Exception as exc:
                            logger.warning("Failed reading live Kite margin, blocking entry", error=str(exc))
                            available_margin = 0.0

                    risk_res = self.risk_engine.validate_entry(
                        mode=self._mode,
                        symbol=item.symbol,
                        sector=item.sector,
                        price=est_entry,
                        requested_qty=sized_qty,
                        open_positions_count=len(self.portfolio.open_positions),
                        total_capital_deployed=self.portfolio.total_capital_deployed(),
                        symbol_exposure=self.portfolio.symbol_exposure(item.symbol),
                        sector_exposure=self.portfolio.sector_exposure(item.sector),
                        available_margin=available_margin,
                        data_age_sec=self.market_hub.get_freshness_age_sec(item.symbol),
                        intraday_volatility_pct=item.intraday_volatility_pct,
                        kite_connected=self.kite_client.is_connected,
                    )
                    if risk_res.allowed and not self.execution.has_pending_or_duplicate(
                        item.symbol, signal.signal_id
                    ):
                        # Re-check profitability with risk-approved quantity
                        final_cost = self.fee_calculator.evaluate_trade(
                            symbol=item.symbol,
                            side=side_enum,
                            quantity=risk_res.approved_quantity,
                            expected_entry_price=est_entry,
                            expected_exit_price=est_exit,
                            quote=q,
                            product=ProductType.MIS,
                            passive_spread_capture=signal.passive_only,
                        )
                        if final_cost.eligible:
                            order = await self.execution.execute_entry_order(
                                mode=self._mode,
                                symbol=item.symbol,
                                instrument_token=item.instrument_token,
                                side=side_enum,
                                quantity=risk_res.approved_quantity,
                                limit_price=est_entry,
                                quote=q,
                                signal_id=signal.signal_id,
                                passive_only=signal.passive_only,
                                queue_ahead_qty=signal.queue_ahead_qty,
                                execution_probability=signal.execution_probability,
                                observed_flow_qty=(
                                    dynamics.volume_delta
                                    if (dynamics.available and dynamics.volume_delta > 0)
                                    else None
                                ),
                                max_wait_sec=self.settings.order_execution_timeout_sec,
                            )
                            if order.filled_quantity > 0 and order.status in (
                                OrderStatus.COMPLETE,
                                OrderStatus.PARTIAL,
                            ):
                                self.portfolio.open_position(
                                    symbol=item.symbol,
                                    instrument_token=item.instrument_token,
                                    sector=item.sector,
                                    mode=self._mode.value,
                                    side=side_enum,
                                    quantity=order.filled_quantity,
                                    entry_price=order.average_fill_price,
                                    stop_loss=stop_px,
                                    target_price=est_exit,
                                    is_spread_capture=signal.passive_only,
                                )

            scanner_rows.append(
                {
                    "symbol": item.symbol,
                    "ltp": item.ltp,
                    "day_change_pct": item.day_change_pct,
                    "mover_tag": item.mover_tag,
                    "best_bid": item.best_bid,
                    "best_ask": item.best_ask,
                    "spread": item.spread,
                    "spread_pct": item.spread_pct,
                    "volume": item.volume,
                    "relative_volume": item.relative_volume,
                    "market_cap_cr": item.market_cap_cr,
                    "liquidity_score": item.liquidity_score,
                    "composite_rank_score": item.composite_rank_score,
                    "strategy_signal": signal.action.value if signal else "EXCLUDED",
                    "confidence": signal.confidence if signal else 0.0,
                    "obi": signal.order_book_imbalance if signal else 0.0,
                    "estimated_net_profit": cost_eval.estimated_net_profit if cost_eval else 0.0,
                    "total_estimated_cost": cost_eval.total_estimated_cost if cost_eval else 0.0,
                    "eligibility": eligibility_status,
                    "passed_filters": item.passed_filters,
                    "rejection_reasons": item.rejection_reasons
                    if not item.passed_filters
                    else (cost_eval.rejection_reasons if cost_eval and not cost_eval.eligible else []),
                }
            )

        # Sort scanner rows so passed & highest ranked appear on top
        scanner_rows.sort(key=lambda r: (r["passed_filters"], r["composite_rank_score"]), reverse=True)
        self._latest_scanner_rows = scanner_rows
        self._latest_signals = signals_summary
        self._latest_selected_count = len(selected)

        snapshot = self.dashboard_snapshot()
        now_mono = time.monotonic()
        if (
            not throttle_ws
            or not skip_ingest
            or pending_exits
            or (execute_trades and not self._running)
            or (now_mono - self._last_ws_publish_mono) >= self._ws_publish_min_interval_sec
        ):
            self._last_ws_publish_mono = now_mono
            await self.event_bus.publish("state_update", snapshot)
        return snapshot

    async def _acquire_quotes(self) -> tuple[list[MarketQuote], bool]:
        market_open = is_nse_market_hours()
        # 1. Zerodha Kite Connect live data: used in LIVE mode and automatically in PAPER/OBSERVATION during NSE market hours
        if self.kite_client.is_connected and (self._mode == TradingMode.LIVE or market_open):
            self.market_hub.clear_synthetic()
            if self._kite_ws is None:
                await self.start_kite_streaming()
            # Prefer real-time WebSocket ticks if KiteTicker stream is healthy and fresh
            if self._kite_ws is not None and self._kite_ws.is_connected and not self.market_hub.is_stale():
                ws_quotes = [q for q in self.market_hub.all_quotes() if not q.is_synthetic]
                if ws_quotes:
                    self._active_feed_source = "ZERODHA_KITE"
                    return ws_quotes, True
            # Fallback: query top 1,000 most liquid NSE symbols in chunks of 500 (Kite quote API limit per call)
            eligible_meta = [
                m
                for m in self.scanner._metadata.values()
                if not m.is_restricted and m.series == "EQ" and m.instrument_token != 999001
            ]
            eligible_meta.sort(key=lambda m: m.avg_daily_turnover_cr, reverse=True)
            symbols = [m.symbol for m in eligible_meta[:1000]]
            all_quotes: list[MarketQuote] = []
            try:
                for i in range(0, len(symbols), 500):
                    chunk = symbols[i : i + 500]
                    quotes_dict = await self.kite_client.fetch_quotes(chunk)
                    all_quotes.extend(quotes_dict.values())
                if all_quotes:
                    self._active_feed_source = "ZERODHA_KITE"
                    return all_quotes, False
            except Exception as exc:
                logger.warning("Live quote fetch failed, triggering feed warning", error=str(exc))
                if self._mode == TradingMode.LIVE:
                    self._active_feed_source = "ZERODHA_KITE"
                    return [], False

        # 2. Paper / Observation during NSE market hours without Kite connected: use public live NSE quotes
        if self._mode != TradingMode.LIVE and market_open:
            open_syms = [p.symbol for p in self.portfolio.open_positions]
            live_public_quotes, newly_fetched = await self.public_live_feed.get_quotes_nonblocking(
                extra_symbols=open_syms
            )
            if live_public_quotes:
                self.market_hub.clear_synthetic()
                self._active_feed_source = "NSE_PUBLIC_LIVE"
                return live_public_quotes, (not newly_fetched)

        # 3. Off-hours (market closed / weekend / holiday) or offline fallback for Paper & Observation
        self._active_feed_source = "NSE_SIMULATOR_FEED"
        return self.sim_feed.next_batch(), False

    async def _persist_closed_trade(self, trade: Any) -> None:
        try:
            async with get_db_session() as session:
                repo = TradingRepository(session)
                await repo.record_transaction(
                    {
                        "transaction_id": trade.transaction_id,
                        "position_id": trade.position_id,
                        "mode": trade.mode,
                        "symbol": trade.symbol,
                        "side": trade.side.value,
                        "quantity": trade.quantity,
                        "buy_value": round(trade.entry_price * trade.quantity, 2),
                        "sell_value": round(trade.exit_price * trade.quantity, 2),
                        "gross_pnl": trade.gross_pnl,
                        "total_costs": trade.total_charges,
                        "net_pnl": trade.net_pnl,
                        "capital_deployed": trade.capital_deployed,
                        "net_return_pct": trade.net_return_pct,
                    }
                )
        except Exception as exc:
            logger.warning("Failed persisting closed trade", error=str(exc))

    async def _persist_risk_event(self, event_type: str, severity: str, message: str) -> None:
        try:
            async with get_db_session() as session:
                repo = TradingRepository(session)
                await repo.log_risk_event(event_type=event_type, severity=severity, message=message)
        except Exception as exc:
            logger.warning("Failed persisting risk event", error=str(exc))

    def run_backtest(self, config: BacktestConfig | None = None) -> dict[str, Any]:
        cfg = config or BacktestConfig(starting_capital=self.settings.starting_capital)
        bars = generate_synthetic_historical_bars()
        return self.backtester.run(bars, cfg)

    async def persist_configuration(self, config_key: str, data: dict[str, Any]) -> None:
        try:
            async with get_db_session() as session:
                repo = TradingRepository(session)
                await repo.save_configuration(config_key=config_key, config_json=data)
        except Exception as exc:
            logger.warning("Failed persisting configuration", config_key=config_key, error=str(exc))

    async def load_persisted_configurations(self) -> None:
        """Restore user-saved scanner filters, risk limits, fee settings, and paper capital across restarts."""
        try:
            async with get_db_session() as session:
                repo = TradingRepository(session)
                saved = await repo.get_all_configurations()
        except Exception as exc:
            logger.warning("Could not load persisted configurations", error=str(exc))
            return

        if "scanner" in saved:
            try:
                self.update_scanner_config(ScannerSettings(**saved["scanner"]))
            except Exception as exc:
                logger.warning("Invalid saved scanner config skipped", error=str(exc))
        if "risk" in saved:
            try:
                self.update_risk_config(RiskSettings(**saved["risk"]))
            except Exception as exc:
                logger.warning("Invalid saved risk config skipped", error=str(exc))
        if "fees" in saved:
            try:
                self.update_fee_config(FeeAndProfitSettings(**saved["fees"]))
            except Exception as exc:
                logger.warning("Invalid saved fee config skipped", error=str(exc))
        if "exit" in saved:
            try:
                self.update_exit_config(ExitSettings(**saved["exit"]))
            except Exception as exc:
                logger.warning("Invalid saved exit config skipped", error=str(exc))
        if "paper_capital" in saved and self._mode != TradingMode.LIVE:
            try:
                pc = saved["paper_capital"]
                self.portfolio.set_paper_capital(float(pc["starting_capital"]), reset_session=False)
                self.risk_engine.reconfigure_capital(
                    starting_capital=float(pc["starting_capital"]),
                    max_capital_deployed=pc.get("max_capital_deployed"),
                    max_capital_per_trade=pc.get("max_capital_per_trade"),
                    max_concurrent_positions=pc.get("max_concurrent_positions"),
                    max_trades_per_day=pc.get("max_trades_per_day"),
                    reset_counters=False,
                )
            except Exception as exc:
                logger.warning("Invalid saved paper_capital config skipped", error=str(exc))

    def update_scanner_config(self, cfg: ScannerSettings) -> None:
        self.scanner.update_settings(cfg)

    def query_scanner_rows(
        self, q: str = "", status: str = "all", limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        """Search and filter across all scanned NSE stocks without overloading WebSocket payloads."""
        rows = self._latest_scanner_rows
        term = q.strip().upper()
        if term:
            rows = [r for r in rows if term in r["symbol"]]
        if status == "passed":
            rows = [r for r in rows if r["passed_filters"]]
        elif status == "eligible":
            rows = [r for r in rows if r["eligibility"] == "ELIGIBLE"]
        elif status == "excluded":
            rows = [r for r in rows if not r["passed_filters"]]
        total = len(rows)
        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "rows": rows[offset : offset + limit],
        }

    def update_risk_config(self, cfg: RiskSettings) -> None:
        self.risk_engine.update_settings(cfg)
        self.market_hub.update_stale_threshold(cfg.market_data_stale_sec)

    def update_fee_config(self, cfg: FeeAndProfitSettings) -> None:
        self.fee_calculator.update_settings(cfg)

    def update_exit_config(self, cfg: ExitSettings) -> None:
        self.portfolio._exit_settings = cfg
        self.strategy._config.target_return_pct = cfg.default_profit_target_pct
        self.strategy._config.stop_loss_pct = cfg.default_stop_loss_pct

    def dashboard_snapshot(self) -> dict[str, Any]:
        freshness = self.market_hub.get_freshness_age_sec()
        open_positions = [
            {
                "position_id": p.position_id,
                "symbol": p.symbol,
                "side": p.side.value,
                "quantity": p.quantity,
                "entry_price": p.entry_price,
                "current_price": p.current_price,
                "gross_pnl": p.gross_pnl,
                "entry_charges": p.entry_charges,
                "estimated_exit_costs": p.estimated_exit_charges,
                "net_pnl": p.estimated_net_pnl,
                "stop_loss": p.stop_loss,
                "target_price": p.target_price,
                "trailing_stop": p.trailing_stop,
                "holding_duration_sec": int((utc_now() - p.opened_at).total_seconds()),
            }
            for p in self.portfolio.open_positions
        ]
        closed_trades = [
            {
                "transaction_id": t.transaction_id,
                "symbol": t.symbol,
                "side": t.side.value,
                "quantity": t.quantity,
                "entry_price": t.entry_price,
                "exit_price": t.exit_price,
                "gross_pnl": t.gross_pnl,
                "total_charges": t.total_charges,
                "net_pnl": t.net_pnl,
                "net_return_pct": t.net_return_pct,
                "exit_reason": t.exit_reason.value,
                "closed_at": t.closed_at.isoformat(),
            }
            for t in reversed(self.portfolio.closed_trades[-50:])
        ]
        return {
            "timestamp": utc_now().isoformat(),
            "system_status": {
                "kite_api_connected": self.kite_client.is_connected,
                "kite_configured": self.kite_client.is_configured,
                "websocket_connected": self._kite_ws.is_connected if self._kite_ws else False,
                "feed_source": self._active_feed_source,
                "nse_market_open": is_nse_market_hours(),
                "market_data_freshness_sec": None if freshness == float("inf") else round(freshness, 2),
                "market_data_stale": self.market_hub.is_stale(),
                "engine_cycle_interval_sec": self.settings.engine_cycle_interval_sec,
                "market_data_stale_sec": self.risk_engine.settings.market_data_stale_sec,
                "trading_engine_running": self._running,
                "trading_engine_state": self.risk_engine.engine_state.value,
                "trading_mode": self._mode.value,
                "available_capital": self._live_demat_funds
                if (self._mode == TradingMode.LIVE and self._live_demat_funds is not None)
                else self.portfolio.available_capital,
                "demat_available_funds": self._live_demat_funds,
                "risk_status": self.risk_engine.status_snapshot(),
            },
            "scanner_summary": {
                "total_scanned": len(self._latest_scanner_rows),
                "passed_filters": sum(1 for r in self._latest_scanner_rows if r["passed_filters"]),
                "selected_count": self._latest_selected_count,
                "eligible_signals": sum(1 for r in self._latest_scanner_rows if r["eligibility"] == "ELIGIBLE"),
            },
            "scanner": self._latest_scanner_rows[:100],
            "signals": self._latest_signals,
            "open_positions": open_positions,
            "closed_trades": closed_trades,
            "analytics": self.portfolio.analytics_summary(),
            "risk_events": [
                {
                    "event_type": e.event_type,
                    "severity": e.severity,
                    "symbol": e.symbol,
                    "message": e.message,
                    "created_at": e.created_at.isoformat(),
                }
                for e in reversed(self.risk_engine.recent_events[-25:])
            ],
            "scanner_config": self.scanner.settings.model_dump(),
            "fee_schedule": asdict(self.fee_calculator.schedule),
        }
