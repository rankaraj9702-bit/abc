# NSE Kite Cost-Aware Algorithmic Trading System

A modular, cost-aware, high-liquidity intraday algorithmic trading platform for the Indian equity market (NSE) built for **Zerodha Kite Connect v3**, **FastAPI**, **SQLAlchemy / PostgreSQL**, and **React + TypeScript**.

> **Capital Preservation First:** This system never assumes any trade is profitable. Every candidate trade is rejected unless expected net profit after Zerodha brokerage, STT, NSE transaction & IPFT charges, SEBI turnover fees, stamp duty, GST, bid-ask spread, depth-aware slippage, and a configurable safety margin exceeds minimum net profit and return thresholds.

## Key Features
- **3 Independent Trading Modes:** `OBSERVATION` (signals + cost math only), `PAPER` (default startup mode with realistic L5 depth/partial-fill simulator), and `LIVE` (Zerodha Kite Connect v3 limit orders, requiring explicit user confirmation, passphrase, and verified Kite session).
- **Dynamic NSE Stock Scanner:** Filters ₹20–₹500 equities with ₹500+ Cr market cap, ₹10+ Cr avg turnover, >= 1.5x relative volume, tight spreads, sufficient L5 depth, and circuit-limit safety, excluding suspended/restricted (`BE`/`BZ`/`T2T`) scrips.
- **Multi-Factor Microstructure Strategy:** Combines Bid-Ask Spread analysis, Volume Breakout (anti-chasing VWAP extension guard), Order-Book Imbalance (`(BidQty - AskQty)/(BidQty + AskQty)`), and multi-interval Micro-Momentum (`1s`, `5s`, `10s`, `30s`, `1m`) without fabricating sub-interval precision.
- **Dated Zerodha Net Profitability Engine:** Exact intraday (`MIS`) and delivery (`CNC`) fee calculation and pre-trade gating.
- **Risk & Automatic Exit Engine:** Per-trade, per-stock, per-sector, daily loss lockout, consecutive-loss suspension, stale feed guard, API disconnect guard, EOD square-off (`15:15 IST`), trailing stop, and liquidity-deterioration exits evaluated on **net realizable P&L**.
- **Bias-Free Backtesting Engine:** Chronological `T+1` open fills, stop-loss-first conservatism, full Zerodha fee deductions, slippage sensitivity sweeps, and time-of-day/per-stock analytics.

## Documentation
- [Installation Guide](docs/INSTALLATION.md)
- [API Reference](docs/API.md)
- [Trading Strategy & Cost Model](docs/TRADING_STRATEGY.md)
- [Deployment Guide](docs/DEPLOYMENT.md)
