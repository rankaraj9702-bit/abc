# Deployment Instructions

## Docker Compose Deployment (PostgreSQL + Redis + Backend + Frontend)

1. Create `.env` from `.env.example` with production PostgreSQL credentials and Kite API keys:
   ```bash
   cp .env.example .env
   ```
2. Build and start all services:
   ```bash
   docker compose up --build -d
   ```
3. Run Alembic migrations inside the backend container:
   ```bash
   docker compose exec backend alembic upgrade head
   ```
4. Access the dashboard at `http://localhost:5173` (Nginx proxies `/api/*` and WebSockets to FastAPI on port `8000`).

## Production Safety Checklist (Before Enabling Phase 10 Live Trading)
1. Confirm `DEFAULT_TRADING_MODE=paper` in `.env` so restarts never auto-enable live orders.
2. Complete extended `PAPER` trading across trending, range-bound, and volatile NSE sessions.
3. Verify `MAX_DAILY_LOSS`, `MAX_CAPITAL_PER_TRADE`, `MAX_CONCURRENT_POSITIONS`, and `EOD_SQUAREOFF_TIME_IST=15:15` (before Zerodha's 15:20 IST MIS auto-square-off).
4. Authenticate Zerodha Kite Connect daily after 06:00 IST via `/api/v1/broker/login-url`.
5. Keep `.secrets/` and `.env` outside version control with `chmod 600` (or Windows ACLs restricted to the service user).
