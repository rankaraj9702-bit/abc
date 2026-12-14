"""Strict pre-trade and runtime risk management engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.core.config import RiskSettings
from app.core.types import EngineState, TradingMode, utc_now


@dataclass
class RiskEventRecord:
    event_type: str
    severity: str
    message: str
    symbol: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)


@dataclass
class RiskCheckResult:
    allowed: bool
    reason: str
    approved_quantity: int = 0


class RiskManagementEngine:
    """Enforces capital, drawdown, exposure, staleness, volatility, and circuit-breaker rules."""

    def __init__(self, settings: RiskSettings) -> None:
        self._settings = settings
        self._engine_state: EngineState = EngineState.IDLE
        self._emergency_stopped: bool = False
        self._daily_loss_locked: bool = False
        self._consecutive_losses: int = 0
        self._trades_today: int = 0
        self._realized_pnl_today: float = 0.0
        self._peak_equity: float = settings.starting_capital
        self._current_equity: float = settings.starting_capital
        self._max_drawdown_pct_today: float = 0.0
        self._events: list[RiskEventRecord] = []

    @property
    def settings(self) -> RiskSettings:
        return self._settings

    def update_settings(self, settings: RiskSettings) -> None:
        self._settings = settings

    @property
    def engine_state(self) -> EngineState:
        return self._engine_state

    def set_engine_state(self, state: EngineState) -> None:
        self._engine_state = state

    @property
    def is_emergency_stopped(self) -> bool:
        return self._emergency_stopped

    @property
    def is_daily_locked(self) -> bool:
        return self._daily_loss_locked

    @property
    def is_consecutive_loss_paused(self) -> bool:
        return self._consecutive_losses >= self._settings.max_consecutive_losses

    def reset_consecutive_loss_pause(self) -> None:
        self._consecutive_losses = 0
        if not self._daily_loss_locked and not self._emergency_stopped:
            self._engine_state = EngineState.PAUSED

    @property
    def recent_events(self) -> list[RiskEventRecord]:
        return list(self._events[-100:])

    def record_event(
        self, event_type: str, severity: str, message: str, symbol: str | None = None, metadata: dict[str, Any] | None = None
    ) -> RiskEventRecord:
        evt = RiskEventRecord(
            event_type=event_type,
            severity=severity,
            message=message,
            symbol=symbol,
            metadata=metadata or {},
        )
        self._events.append(evt)
        return evt

    def trigger_emergency_stop(self, reason: str = "Manual emergency stop triggered") -> RiskEventRecord:
        self._emergency_stopped = True
        self._engine_state = EngineState.EMERGENCY_STOP
        return self.record_event("EMERGENCY_STOP", "CRITICAL", reason)

    def reset_emergency_stop(self) -> None:
        self._emergency_stopped = False
        if not self._daily_loss_locked:
            self._engine_state = EngineState.PAUSED

    def record_trade_outcome(self, net_pnl: float) -> None:
        self._trades_today += 1
        self._realized_pnl_today = round(self._realized_pnl_today + net_pnl, 2)
        self._current_equity = round(self._settings.starting_capital + self._realized_pnl_today, 2)
        self._peak_equity = max(self._peak_equity, self._current_equity)
        if self._peak_equity > 0:
            dd_pct = ((self._peak_equity - self._current_equity) / self._peak_equity) * 100.0
            self._max_drawdown_pct_today = max(self._max_drawdown_pct_today, round(dd_pct, 4))

        if net_pnl < 0:
            self._consecutive_losses += 1
        else:
            self._consecutive_losses = 0

        if self._realized_pnl_today <= -self._settings.max_daily_loss:
            self._daily_loss_locked = True
            self._engine_state = EngineState.LOCKED_OUT
            self.record_event(
                "DAILY_LOSS_LOCKOUT",
                "CRITICAL",
                f"Daily net loss ₹{abs(self._realized_pnl_today):.2f} hit limit ₹{self._settings.max_daily_loss:.2f}",
            )
        elif self._max_drawdown_pct_today >= self._settings.max_daily_drawdown_pct:
            self._daily_loss_locked = True
            self._engine_state = EngineState.LOCKED_OUT
            self.record_event(
                "MAX_DRAWDOWN_LOCKOUT",
                "CRITICAL",
                f"Daily drawdown {self._max_drawdown_pct_today:.2f}% hit limit {self._settings.max_daily_drawdown_pct:.2f}%",
            )
        elif self._consecutive_losses >= self._settings.max_consecutive_losses:
            self._engine_state = EngineState.PAUSED
            self.record_event(
                "CONSECUTIVE_LOSS_SUSPENSION",
                "WARNING",
                f"Trading auto-suspended after {self._consecutive_losses} consecutive losses",
            )

    def reset_daily_counters(self) -> None:
        self._daily_loss_locked = False
        self._consecutive_losses = 0
        self._trades_today = 0
        self._realized_pnl_today = 0.0
        self._peak_equity = self._settings.starting_capital
        self._current_equity = self._settings.starting_capital
        self._max_drawdown_pct_today = 0.0

    def reconfigure_capital(
        self,
        starting_capital: float,
        max_capital_deployed: float | None = None,
        max_capital_per_trade: float | None = None,
        max_concurrent_positions: int | None = None,
        max_trades_per_day: int | None = None,
        reset_counters: bool = True,
    ) -> None:
        """Update and proportionally scale capital & exposure limits for paper editing or live Demat funds."""
        self._settings.starting_capital = round(starting_capital, 2)
        if max_capital_deployed is not None:
            self._settings.max_capital_deployed = round(min(max_capital_deployed, starting_capital), 2)
        else:
            self._settings.max_capital_deployed = round(starting_capital * 0.80, 2)

        if max_capital_per_trade is not None:
            self._settings.max_capital_per_trade = round(
                min(max_capital_per_trade, self._settings.max_capital_deployed), 2
            )
        else:
            self._settings.max_capital_per_trade = round(self._settings.max_capital_deployed * 0.25, 2)

        if max_concurrent_positions is not None:
            self._settings.max_concurrent_positions = max(1, min(50, int(max_concurrent_positions)))

        if max_trades_per_day is not None:
            self._settings.max_trades_per_day = max(1, int(max_trades_per_day))

        # Scale per-stock, sector, and loss caps proportionally so larger capital is actually deployable
        self._settings.max_exposure_per_stock = round(
            min(
                self._settings.max_capital_deployed,
                max(self._settings.max_capital_per_trade, round(starting_capital * 0.25, 2)),
            ),
            2,
        )
        self._settings.max_sector_exposure = round(
            min(
                self._settings.max_capital_deployed,
                max(self._settings.max_exposure_per_stock, round(starting_capital * 0.45, 2)),
            ),
            2,
        )
        self._settings.max_loss_per_trade = round(
            max(100.0, self._settings.max_capital_per_trade * 0.006), 2
        )
        self._settings.max_daily_loss = round(
            max(500.0, starting_capital * (self._settings.max_daily_drawdown_pct / 100.0)), 2
        )
        if reset_counters:
            self.reset_daily_counters()
        else:
            self._peak_equity = max(self._peak_equity, starting_capital)
            self._current_equity = round(starting_capital + self._realized_pnl_today, 2)

    def calculate_position_size(self, price: float, stop_loss_price: float) -> int:
        """Compute conservative integer share count respecting per-trade capital and max loss per trade."""
        if price <= 0:
            return 0
        qty_by_capital = int(self._settings.max_capital_per_trade // price)
        risk_per_share = abs(price - stop_loss_price)
        if risk_per_share > 0:
            qty_by_risk = int(self._settings.max_loss_per_trade // risk_per_share)
            return max(0, min(qty_by_capital, qty_by_risk))
        return max(0, qty_by_capital)

    def validate_entry(
        self,
        *,
        mode: TradingMode,
        symbol: str,
        sector: str,
        price: float,
        requested_qty: int,
        open_positions_count: int,
        total_capital_deployed: float,
        symbol_exposure: float,
        sector_exposure: float,
        available_margin: float,
        data_age_sec: float,
        intraday_volatility_pct: float,
        kite_connected: bool,
    ) -> RiskCheckResult:
        s = self._settings

        if self._emergency_stopped or self._engine_state == EngineState.EMERGENCY_STOP:
            return RiskCheckResult(False, "Emergency stop is active")
        if self._daily_loss_locked or self._engine_state == EngineState.LOCKED_OUT:
            return RiskCheckResult(False, "Daily loss / drawdown lockout active")
        if self._consecutive_losses >= s.max_consecutive_losses:
            return RiskCheckResult(False, f"Suspended after {self._consecutive_losses} consecutive losses")
        if mode == TradingMode.LIVE and not kite_connected:
            self.record_event("API_DISCONNECTED", "CRITICAL", "Blocked live order: Kite API disconnected", symbol)
            return RiskCheckResult(False, "Kite API disconnected in LIVE mode")
        if data_age_sec > s.market_data_stale_sec:
            self.record_event("STALE_MARKET_DATA", "WARNING", f"Stale data ({data_age_sec:.1f}s) for {symbol}", symbol)
            return RiskCheckResult(False, f"Market data stale ({data_age_sec:.1f}s > {s.market_data_stale_sec:.1f}s)")
        if intraday_volatility_pct > s.max_intraday_volatility_pct:
            self.record_event(
                "ABNORMAL_VOLATILITY",
                "WARNING",
                f"Abnormal intraday volatility {intraday_volatility_pct:.2f}% on {symbol}",
                symbol,
            )
            return RiskCheckResult(False, f"Abnormal volatility ({intraday_volatility_pct:.2f}%)")
        if self._trades_today >= s.max_trades_per_day:
            if not self._events or self._events[-1].event_type != "MAX_TRADES_REACHED":
                self.record_event(
                    "MAX_TRADES_REACHED",
                    "WARNING",
                    f"Max daily trades ({self._trades_today} / {s.max_trades_per_day}) reached. Extend limit to continue.",
                )
            return RiskCheckResult(False, f"Max daily trades ({s.max_trades_per_day}) reached")
        if open_positions_count >= s.max_concurrent_positions:
            return RiskCheckResult(False, f"Max concurrent positions ({s.max_concurrent_positions}) reached")
        if requested_qty <= 0 or price <= 0:
            return RiskCheckResult(False, "Invalid requested quantity or price")

        # Clamp quantity to remaining capital, stock exposure, sector exposure, and available margin
        rem_capital = max(0.0, s.max_capital_deployed - total_capital_deployed)
        rem_trade = s.max_capital_per_trade
        rem_stock = max(0.0, s.max_exposure_per_stock - symbol_exposure)
        rem_sector = max(0.0, s.max_sector_exposure - sector_exposure)
        max_notional = min(rem_capital, rem_trade, rem_stock, rem_sector, available_margin)
        max_qty = int(max_notional // price)
        approved_qty = min(requested_qty, max_qty)

        if approved_qty <= 0:
            return RiskCheckResult(False, "Insufficient capital / exposure / margin headroom")

        return RiskCheckResult(True, "Risk checks passed", approved_quantity=approved_qty)

    def status_snapshot(self) -> dict[str, Any]:
        return {
            "engine_state": self._engine_state.value,
            "emergency_stopped": self._emergency_stopped,
            "daily_loss_locked": self._daily_loss_locked,
            "consecutive_losses": self._consecutive_losses,
            "trades_today": self._trades_today,
            "realized_pnl_today": self._realized_pnl_today,
            "max_drawdown_pct_today": self._max_drawdown_pct_today,
            "current_equity": self._current_equity,
            "limits": self._settings.model_dump(),
        }
