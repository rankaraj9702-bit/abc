"""Bias-free chronological backtesting engine with cost-aware gating and slippage sensitivity."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.types import OrderSide, ProductType
from app.fees.calculator import NetProfitabilityCalculator

IST = timezone(timedelta(hours=5, minutes=30))


@dataclass
class HistoricalBar:
    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    spread_pct: float = 0.05


@dataclass
class BacktestConfig:
    starting_capital: float = 100_000.0
    capital_per_trade: float = 20_000.0
    target_pct: float = 0.45
    stop_loss_pct: float = 0.25
    max_holding_bars: int = 10
    min_volume_spike_ratio: float = 1.5
    min_momentum_pct: float = 0.12
    base_slippage_pct: float = 0.03
    slippage_multipliers: list[float] = field(default_factory=lambda: [1.0, 1.5, 2.0])


@dataclass
class BacktestTrade:
    symbol: str
    side: OrderSide
    quantity: int
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    gross_pnl: float
    total_costs: float
    net_pnl: float
    exit_reason: str


class BacktestEngine:
    """Strict chronological bar-by-bar backtester with T+1 conservative fills and zero look-ahead bias."""

    def __init__(self, fee_calculator: NetProfitabilityCalculator) -> None:
        self._fee_calc = fee_calculator

    def run(self, bars_by_symbol: dict[str, list[HistoricalBar]], config: BacktestConfig) -> dict[str, Any]:
        primary = self._simulate_single_pass(bars_by_symbol, config, slippage_mult=1.0)
        sensitivity = []
        for mult in config.slippage_multipliers:
            res = self._simulate_single_pass(bars_by_symbol, config, slippage_mult=mult)
            sensitivity.append(
                {
                    "slippage_multiplier": mult,
                    "effective_slippage_pct": round(config.base_slippage_pct * mult, 4),
                    "total_trades": res["summary"]["total_trades"],
                    "net_profit": res["summary"]["total_net_profit"],
                    "win_rate_pct": res["summary"]["win_rate_pct"],
                    "profit_factor": res["summary"]["profit_factor"],
                }
            )
        primary["slippage_sensitivity"] = sensitivity
        primary["execution_assumptions"] = {
            "fill_timing": "Signal evaluated on bar T close; filled conservatively on bar T+1 open + slippage",
            "look_ahead_bias": False,
            "survivorship_bias": False,
            "stop_priority": "Conservative: stop-loss checked before target when both occur inside same bar",
            "fee_schedule_date": self._fee_calc.schedule.effective_date,
        }
        return primary

    def _simulate_single_pass(
        self,
        bars_by_symbol: dict[str, list[HistoricalBar]],
        config: BacktestConfig,
        slippage_mult: float,
    ) -> dict[str, Any]:
        all_trades: list[BacktestTrade] = []
        slip_frac = (config.base_slippage_pct * slippage_mult) / 100.0

        for symbol, raw_bars in bars_by_symbol.items():
            # Sort strictly ascending by timestamp
            bars = sorted(raw_bars, key=lambda b: b.timestamp)
            if len(bars) < 25:
                continue

            i = 20
            while i < len(bars) - 2:
                window = bars[i - 20 : i + 1]
                cur = bars[i]
                avg_vol = sum(b.volume for b in window[:-1]) / 20.0
                rel_vol = cur.volume / avg_vol if avg_vol > 0 else 1.0
                prev_close = bars[i - 1].close
                mom_pct = ((cur.close - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0

                side: OrderSide | None = None
                if rel_vol >= config.min_volume_spike_ratio and mom_pct >= config.min_momentum_pct:
                    side = OrderSide.BUY
                elif rel_vol >= config.min_volume_spike_ratio and mom_pct <= -config.min_momentum_pct:
                    side = OrderSide.SELL

                if side is None:
                    i += 1
                    continue

                # T+1 entry at next bar open + adverse slippage (zero look-ahead)
                next_bar = bars[i + 1]
                entry_px = round(
                    next_bar.open * (1.0 + slip_frac)
                    if side == OrderSide.BUY
                    else next_bar.open * (1.0 - slip_frac),
                    2,
                )
                qty = int(config.capital_per_trade // entry_px)
                if qty <= 0:
                    i += 1
                    continue

                target_px = round(
                    entry_px * (1.0 + config.target_pct / 100.0)
                    if side == OrderSide.BUY
                    else entry_px * (1.0 - config.target_pct / 100.0),
                    2,
                )
                stop_px = round(
                    entry_px * (1.0 - config.stop_loss_pct / 100.0)
                    if side == OrderSide.BUY
                    else entry_px * (1.0 + config.stop_loss_pct / 100.0),
                    2,
                )

                # Pre-trade net profitability gate BEFORE simulating entry
                gate = self._fee_calc.evaluate_trade(
                    symbol=symbol,
                    side=side,
                    quantity=qty,
                    expected_entry_price=entry_px,
                    expected_exit_price=target_px,
                    product=ProductType.MIS,
                )
                if not gate.eligible:
                    i += 1
                    continue

                # Simulate forward bar-by-bar up to max_holding_bars
                exit_idx = min(len(bars) - 1, i + 1 + config.max_holding_bars)
                exit_px = bars[exit_idx].close
                exit_reason = "TIME_LIMIT"

                for j in range(i + 1, exit_idx + 1):
                    b = bars[j]
                    if side == OrderSide.BUY:
                        # Conservative order: check stop-loss first
                        if b.low <= stop_px:
                            exit_px = round(stop_px * (1.0 - slip_frac), 2)
                            exit_idx = j
                            exit_reason = "STOP_LOSS"
                            break
                        if b.high >= target_px:
                            exit_px = round(target_px * (1.0 - slip_frac * 0.5), 2)
                            exit_idx = j
                            exit_reason = "TARGET"
                            break
                    else:
                        if b.high >= stop_px:
                            exit_px = round(stop_px * (1.0 + slip_frac), 2)
                            exit_idx = j
                            exit_reason = "STOP_LOSS"
                            break
                        if b.low <= target_px:
                            exit_px = round(target_px * (1.0 + slip_frac * 0.5), 2)
                            exit_idx = j
                            exit_reason = "TARGET"
                            break

                buy_val = (entry_px if side == OrderSide.BUY else exit_px) * qty
                sell_val = (exit_px if side == OrderSide.BUY else entry_px) * qty
                charges = self._fee_calc.calculate_order_charges(
                    buy_value=buy_val, sell_value=sell_val, product=ProductType.MIS
                )
                gross = round(sell_val - buy_val, 2)
                costs = round(charges["total"], 2)
                net = round(gross - costs, 2)

                all_trades.append(
                    BacktestTrade(
                        symbol=symbol,
                        side=side,
                        quantity=qty,
                        entry_time=next_bar.timestamp,
                        exit_time=bars[exit_idx].timestamp,
                        entry_price=entry_px,
                        exit_price=exit_px,
                        gross_pnl=gross,
                        total_costs=costs,
                        net_pnl=net,
                        exit_reason=exit_reason,
                    )
                )
                i = exit_idx + 1

        return self._compile_report(all_trades, config.starting_capital)

    @staticmethod
    def _compile_report(trades: list[BacktestTrade], starting_capital: float) -> dict[str, Any]:
        trades.sort(key=lambda t: t.exit_time)
        n = len(trades)
        wins = [t for t in trades if t.net_pnl > 0]
        losses = [t for t in trades if t.net_pnl <= 0]
        total_net = round(sum(t.net_pnl for t in trades), 2)
        total_gross = round(sum(t.gross_pnl for t in trades), 2)
        total_costs = round(sum(t.total_costs for t in trades), 2)

        sum_win = sum(t.net_pnl for t in wins)
        sum_loss_abs = abs(sum(t.net_pnl for t in losses))
        profit_factor = round(sum_win / sum_loss_abs, 2) if sum_loss_abs > 0 else (99.9 if sum_win > 0 else 0.0)

        equity = starting_capital
        peak = starting_capital
        max_dd_pct = 0.0
        equity_curve = [starting_capital]
        rets: list[float] = []

        by_stock: dict[str, dict[str, Any]] = defaultdict(lambda: {"trades": 0, "wins": 0, "net_pnl": 0.0})
        by_hour: dict[str, dict[str, Any]] = defaultdict(lambda: {"trades": 0, "wins": 0, "net_pnl": 0.0})

        for t in trades:
            equity = round(equity + t.net_pnl, 2)
            equity_curve.append(equity)
            peak = max(peak, equity)
            if peak > 0:
                max_dd_pct = max(max_dd_pct, ((peak - equity) / peak) * 100.0)
            deployed = t.entry_price * t.quantity
            if deployed > 0:
                rets.append((t.net_pnl / deployed) * 100.0)

            s_bucket = by_stock[t.symbol]
            s_bucket["trades"] += 1
            s_bucket["wins"] += 1 if t.net_pnl > 0 else 0
            s_bucket["net_pnl"] = round(s_bucket["net_pnl"] + t.net_pnl, 2)

            hr_label = t.entry_time.astimezone(IST).strftime("%H:00 IST")
            h_bucket = by_hour[hr_label]
            h_bucket["trades"] += 1
            h_bucket["wins"] += 1 if t.net_pnl > 0 else 0
            h_bucket["net_pnl"] = round(h_bucket["net_pnl"] + t.net_pnl, 2)

        sharpe = 0.0
        if len(rets) >= 2:
            mean_r = sum(rets) / len(rets)
            std_r = math.sqrt(sum((r - mean_r) ** 2 for r in rets) / (len(rets) - 1))
            if std_r > 0:
                sharpe = round((mean_r / std_r) * math.sqrt(len(rets)), 2)

        return {
            "summary": {
                "total_trades": n,
                "winning_trades": len(wins),
                "losing_trades": len(losses),
                "win_rate_pct": round((len(wins) / n) * 100.0, 2) if n > 0 else 0.0,
                "total_gross_profit": total_gross,
                "total_transaction_costs": total_costs,
                "total_net_profit": total_net,
                "avg_net_profit_per_win": round(sum_win / len(wins), 2) if wins else 0.0,
                "avg_net_loss_per_loss": round(-sum_loss_abs / len(losses), 2) if losses else 0.0,
                "profit_factor": profit_factor,
                "max_drawdown_pct": round(max_dd_pct, 2),
                "sharpe_ratio": sharpe,
                "return_on_capital_pct": round((total_net / starting_capital) * 100.0, 2)
                if starting_capital > 0
                else 0.0,
            },
            "by_stock": [{"symbol": k, **v} for k, v in sorted(by_stock.items())],
            "by_time_of_day": [{"hour": k, **v} for k, v in sorted(by_hour.items())],
            "equity_curve": equity_curve[-150:],
        }


def generate_synthetic_historical_bars(
    symbols: list[str] | None = None, bars_per_symbol: int = 120, seed: int = 7
) -> dict[str, list[HistoricalBar]]:
    """Generate deterministic 1-minute historical bars for backtest demonstration & verification."""
    import random

    rng = random.Random(seed)
    target_symbols = symbols or ["TATASTEEL", "FEDERALBNK", "SAIL", "BEL", "ONGC"]
    start_dt = datetime(2026, 12, 10, 9, 15, tzinfo=IST).astimezone(timezone.utc)
    result: dict[str, list[HistoricalBar]] = {}

    for idx, sym in enumerate(target_symbols):
        px = 120.0 + idx * 45.0
        bars: list[HistoricalBar] = []
        for step in range(bars_per_symbol):
            ts = start_dt + timedelta(minutes=step)
            in_breakout = (step % 22) in (0, 1, 2, 3, 4)
            vol_spike = 2.2 if in_breakout else 1.0
            drift = (0.0018 if in_breakout else rng.gauss(0.0, 0.0007))
            open_px = round(px, 2)
            close_px = round(max(25.0, open_px * (1.0 + drift)), 2)
            high_px = round(max(open_px, close_px) * (1.0 + abs(rng.gauss(0.0, 0.0015))), 2)
            low_px = round(min(open_px, close_px) * (1.0 - abs(rng.gauss(0.0, 0.0015))), 2)
            px = close_px
            bars.append(
                HistoricalBar(
                    symbol=sym,
                    timestamp=ts,
                    open=open_px,
                    high=high_px,
                    low=low_px,
                    close=close_px,
                    volume=int(25000 * vol_spike * rng.uniform(0.8, 1.3)),
                )
            )
        result[sym] = bars
    return result
