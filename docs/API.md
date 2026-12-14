# REST & WebSocket API Documentation

Base URL: `http://127.0.0.1:8000/api/v1`

## Health & Dashboard
- `GET /health` — System health, current trading mode, Kite connection state, and market data freshness.
- `GET /dashboard` — Full snapshot: `system_status`, `scanner`, `signals`, `open_positions`, `closed_trades`, `analytics`, `risk_events`, `fee_schedule`.
- `WS /api/v1/ws/dashboard` — Live WebSocket stream pushing `state_update` dashboard snapshots.

## Engine & Mode Controls
- `POST /engine/start` — Start automated scan-evaluate-trade loop.
- `POST /engine/stop` — Pause automated loop (does not close positions).
- `POST /engine/step` — Execute one deterministic cycle (useful for testing/stepping).
- `POST /engine/emergency-stop` — Immediately halts engine, triggers emergency stop, and squares off all open positions.
- `POST /engine/emergency-reset` — Clears emergency stop state (remains paused).
- `POST /engine/mode` — Switch between `observation`, `paper`, and `live`.
  - Switching to `live` requires `confirm_live_acknowledgement: true`, valid `passphrase` matching `LIVE_TRADING_AUTH_PASSPHRASE`, and an authenticated Kite Connect session.

## Configuration
- `GET /config` — Retrieve current `scanner`, `risk`, `fees`, and `exit` settings.
- `PUT /config/scanner` — Update `ScannerSettings`.
- `PUT /config/risk` — Update `RiskSettings`.
- `PUT /config/fees` — Update `FeeAndProfitSettings`.
- `PUT /config/exit` — Update `ExitSettings`.

## Fee Simulator & Backtester
- `POST /fees/preview` — Evaluate complete Zerodha fee breakdown, spread/depth slippage, and eligibility for a proposed trade.
- `POST /backtest/run` — Run chronological `T+1` backtest with slippage sensitivity sweeps (`1.0x`, `1.5x`, `2.0x`).

## Zerodha Kite Connect Authentication
- `GET /broker/status` — Check whether credentials are configured and session is authenticated.
- `GET /broker/login-url` — Get Zerodha Kite Connect login URL.
- `POST /broker/session` — Exchange `request_token` for daily `access_token`.
- `GET /broker/callback` — OAuth redirect callback handler from Kite login.
