# Trading Strategy & Net Profitability Architecture

## 1. Stock Selection (`backend/app/scanner/engine.py`)
The scanner evaluates NSE equities and excludes:
- Securities outside `₹20–₹500` (configurable)
- Market cap `< ₹500 Cr`, avg daily turnover `< ₹10 Cr`, or avg volume below threshold
- Relative volume `< 1.5x`
- Suspended or restricted series (`BE`, `BZ`, `SM`, `ST`, `T2T`)
- Abnormal bid-ask spreads (`> 0.25%`) or insufficient top-5 order-book depth
- Stocks within `3.0%` of upper or lower circuit limits

Eligible stocks are ranked using liquidity score (40%), relative volume (20%), market cap (15%), moderate intraday volatility (15%), and momentum (10%). Nominal low share price is never rewarded.

## 2. Composite Microstructure Strategy (`backend/app/strategies/engine.py`)
Signals require multi-factor agreement:
- **Bid-Ask Spread:** Penalizes wide spreads and thin BBO quantities; places limit orders near/inside BBO rather than blind market orders.
- **Volume Breakout:** Requires relative volume expansion (`>= 1.6x`) while rejecting trades extended `> 1.25%` from VWAP.
- **Order-Book Imbalance:** `OBI = (BidQty - AskQty) / (BidQty + AskQty)` over top-5 depth levels, used only alongside momentum, spread, and volume confirmation.
- **Micro-Momentum (`1s`, `5s`, `10s`, `30s`, `60s`):** Computes returns strictly when tick density supports the requested interval; never interpolates or fabricates `1s` precision from coarse bars.

## 3. Zerodha Fee Schedule & Net Profitability Gate (`backend/app/fees/calculator.py`)
Default schedule (`2026-01-01`) for **NSE Equity Intraday (`MIS`)**:
- **Brokerage:** `min(0.03% × leg turnover, ₹20)` per executed order (buy and sell legs evaluated separately).
- **STT:** `0.025%` on **sell** turnover only.
- **NSE Exchange Transaction + IPFT:** `0.00307%` on total turnover (`0.00297%` NSE + `0.0001%` IPFT).
- **SEBI Charges:** `0.0001%` (`₹10/crore`) on total turnover.
- **Stamp Duty:** `0.003%` on **buy** turnover only.
- **GST:** `18%` on `(Brokerage + NSE Exchange Charges + SEBI Charges)`.
- **DP Charges:** `₹0` for `MIS` intraday (delivery `CNC` sell applies `₹15.34`/`₹15.05` incl. GST).
- **Spread & Depth-Aware Slippage:** Walks Level-1 to Level-5 order-book quantities to compute realistic VWAP fill impact on both entry and expected exit.

A trade is **rejected** if estimated net profit `<= 0`, safety-adjusted net profit `< ₹25` (configurable), net return `< 0.12%`, slippage `> 0.06%`, or displayed depth is insufficient for entry or exit.

## 4. Automatic Exit Engine (`backend/app/portfolio/manager.py`)
Open positions are marked to executable BBO (`best_bid` for long, `best_ask` for short) minus estimated exit costs, and exit automatically on:
1. Net profit target (net realizable P&L basis)
2. Stop-loss / Max adverse movement
3. Trailing stop-loss
4. Liquidity deterioration (priority risk reduction if depth shrinks or spread widens)
5. Max holding duration (default `300s`)
6. End-of-day square-off (`15:15 IST`)
7. Emergency stop
