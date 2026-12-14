"""Application configuration and runtime settings with strict secret isolation."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.types import TradingMode


class ScannerSettings(BaseSettings):
    min_price: float = Field(default=20.0, ge=1.0)
    max_price: float = Field(default=500.0, ge=10.0)
    min_market_cap_cr: float = Field(default=500.0, ge=0.0)
    min_avg_daily_turnover_cr: float = Field(default=10.0, ge=0.0)
    min_relative_volume: float = Field(default=1.5, ge=0.1)
    min_avg_daily_volume: int = Field(default=200_000, ge=0)
    max_spread_pct: float = Field(default=0.25, gt=0.0)
    min_circuit_distance_pct: float = Field(default=3.0, ge=0.0)
    min_top5_depth_value_inr: float = Field(default=100_000.0, ge=0.0)
    top_n_stocks: int = Field(default=15, ge=5, le=20)
    excluded_series: list[str] = Field(default_factory=lambda: ["BE", "BZ", "SM", "ST", "T2T"])


class RiskSettings(BaseSettings):
    starting_capital: float = Field(default=100_000.0, gt=0.0)
    max_capital_deployed: float = Field(default=80_000.0, gt=0.0)
    max_capital_per_trade: float = Field(default=20_000.0, gt=0.0)
    max_concurrent_positions: int = Field(default=4, ge=1, le=50)
    max_trades_per_day: int = Field(default=30, ge=1)
    max_daily_loss: float = Field(default=2_000.0, gt=0.0)
    max_loss_per_trade: float = Field(default=500.0, gt=0.0)
    max_daily_drawdown_pct: float = Field(default=2.5, gt=0.0, le=50.0)
    max_exposure_per_stock: float = Field(default=25_000.0, gt=0.0)
    max_sector_exposure: float = Field(default=40_000.0, gt=0.0)
    max_consecutive_losses: int = Field(default=3, ge=1)
    max_intraday_volatility_pct: float = Field(default=6.0, gt=0.0)
    market_data_stale_sec: float = Field(default=5.0, gt=0.5)


class FeeAndProfitSettings(BaseSettings):
    min_net_profit_inr: float = Field(default=25.0, gt=0.0)
    min_net_return_pct: float = Field(default=0.12, gt=0.0)
    profit_safety_margin_pct: float = Field(default=15.0, ge=0.0)
    max_slippage_pct: float = Field(default=0.06, ge=0.0)
    use_effective_fee_date: str = Field(default="2026-01-01")
    dp_gender_rate: Literal["male", "female"] = "male"
    stcg_tax_rate_pct: float = Field(default=20.0, ge=0.0, le=50.0)


class ExitSettings(BaseSettings):
    default_profit_target_pct: float = Field(default=0.32, gt=0.05)
    default_stop_loss_pct: float = Field(default=0.22, gt=0.05)
    default_trailing_stop_pct: float = Field(default=0.08, gt=0.02)
    max_holding_duration_sec: int = Field(default=3600, ge=10)
    max_inventory_holding_sec: int = Field(default=180, ge=5)
    eod_squareoff_time_ist: str = Field(default="15:15")
    order_execution_timeout_sec: float = Field(default=8.0, ge=1.0)
    min_exit_liquidity_ratio: float = Field(default=0.35, gt=0.0, le=1.0)
    exit_on_liquidity_deterioration: bool = True


class Settings(BaseSettings):
    """Root application configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "NSE Kite Cost-Aware Algo Trader"
    environment: str = "development"
    log_level: str = "INFO"

    # Safety rule: Never auto-boot into LIVE trading.
    default_trading_mode: TradingMode = TradingMode.PAPER
    live_trading_auth_passphrase: SecretStr = Field(default=SecretStr("change-this-explicit-live-passphrase"))

    # Zerodha Kite Connect credentials (never hardcoded)
    kite_api_key: str = Field(default="")
    kite_api_secret: SecretStr = Field(default=SecretStr(""))
    kite_redirect_url: str = Field(default="http://127.0.0.1:8000/api/v1/broker/callback")
    kite_access_token: SecretStr = Field(default=SecretStr(""))
    kite_token_file: Path = Field(default=Path(".secrets/kite_token.json"))

    # Storage
    database_url: str = Field(default="sqlite+aiosqlite:///./nse_algo_dev.db")
    sync_database_url: str = Field(default="sqlite:///./nse_algo_dev.db")
    redis_url: str = Field(default="redis://localhost:6379/0")
    use_redis: bool = False

    # Nested runtime sub-configs (also populated directly from flat env vars)
    starting_capital: float = 100_000.0
    max_capital_deployed: float = 80_000.0
    max_capital_per_trade: float = 20_000.0
    max_concurrent_positions: int = 4
    max_trades_per_day: int = 30
    max_daily_loss: float = 2_000.0
    max_loss_per_trade: float = 500.0
    max_daily_drawdown_pct: float = 2.5
    max_exposure_per_stock: float = 25_000.0
    max_sector_exposure: float = 40_000.0
    max_consecutive_losses: int = 3

    scanner_min_price: float = 20.0
    scanner_max_price: float = 500.0
    scanner_min_market_cap_cr: float = 500.0
    scanner_min_avg_daily_turnover_cr: float = 10.0
    scanner_min_relative_volume: float = 1.5
    scanner_min_avg_daily_volume: int = 200_000
    scanner_max_spread_pct: float = 0.25
    scanner_min_circuit_distance_pct: float = 3.0
    scanner_top_n_stocks: int = 15

    min_net_profit_inr: float = 25.0
    min_net_return_pct: float = 0.12
    profit_safety_margin_pct: float = 15.0
    max_slippage_pct: float = 0.06
    use_effective_fee_date: str = "2026-01-01"
    stcg_tax_rate_pct: float = 20.0

    order_execution_timeout_sec: float = 8.0
    default_profit_target_pct: float = 0.32
    default_stop_loss_pct: float = 0.22
    default_trailing_stop_pct: float = 0.08
    max_holding_duration_sec: int = 3600
    max_inventory_holding_sec: int = 180
    eod_squareoff_time_ist: str = "15:15"
    market_data_stale_sec: float = 5.0
    exit_on_liquidity_deterioration: bool = False
    engine_cycle_interval_sec: float = Field(default=0.01, ge=0.01, le=60.0)

    @field_validator("default_trading_mode", mode="before")
    @classmethod
    def force_safe_boot_mode(cls, value: str | TradingMode) -> TradingMode:
        """Even if an env var tries to force live on startup, refuse automatic live activation."""
        mode = TradingMode(value) if isinstance(value, str) else value
        if mode == TradingMode.LIVE:
            return TradingMode.PAPER
        return mode

    def build_scanner_settings(self) -> ScannerSettings:
        return ScannerSettings(
            min_price=self.scanner_min_price,
            max_price=self.scanner_max_price,
            min_market_cap_cr=self.scanner_min_market_cap_cr,
            min_avg_daily_turnover_cr=self.scanner_min_avg_daily_turnover_cr,
            min_relative_volume=self.scanner_min_relative_volume,
            min_avg_daily_volume=self.scanner_min_avg_daily_volume,
            max_spread_pct=self.scanner_max_spread_pct,
            min_circuit_distance_pct=self.scanner_min_circuit_distance_pct,
            top_n_stocks=self.scanner_top_n_stocks,
        )

    def build_risk_settings(self) -> RiskSettings:
        return RiskSettings(
            starting_capital=self.starting_capital,
            max_capital_deployed=self.max_capital_deployed,
            max_capital_per_trade=self.max_capital_per_trade,
            max_concurrent_positions=self.max_concurrent_positions,
            max_trades_per_day=self.max_trades_per_day,
            max_daily_loss=self.max_daily_loss,
            max_loss_per_trade=self.max_loss_per_trade,
            max_daily_drawdown_pct=self.max_daily_drawdown_pct,
            max_exposure_per_stock=self.max_exposure_per_stock,
            max_sector_exposure=self.max_sector_exposure,
            max_consecutive_losses=self.max_consecutive_losses,
            market_data_stale_sec=self.market_data_stale_sec,
        )

    def build_fee_settings(self) -> FeeAndProfitSettings:
        return FeeAndProfitSettings(
            min_net_profit_inr=self.min_net_profit_inr,
            min_net_return_pct=self.min_net_return_pct,
            profit_safety_margin_pct=self.profit_safety_margin_pct,
            max_slippage_pct=self.max_slippage_pct,
            use_effective_fee_date=self.use_effective_fee_date,
            stcg_tax_rate_pct=self.stcg_tax_rate_pct,
        )

    def build_exit_settings(self) -> ExitSettings:
        return ExitSettings(
            default_profit_target_pct=self.default_profit_target_pct,
            default_stop_loss_pct=self.default_stop_loss_pct,
            default_trailing_stop_pct=self.default_trailing_stop_pct,
            max_holding_duration_sec=self.max_holding_duration_sec,
            max_inventory_holding_sec=self.max_inventory_holding_sec,
            eod_squareoff_time_ist=self.eod_squareoff_time_ist,
            order_execution_timeout_sec=self.order_execution_timeout_sec,
            exit_on_liquidity_deterioration=self.exit_on_liquidity_deterioration,
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
