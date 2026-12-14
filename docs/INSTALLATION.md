# Installation Guide

## Prerequisites
- **Python 3.11+**
- **Node.js 20+** and `npm`
- **PostgreSQL 16+** (or SQLite for local development/testing)
- **Redis 7+** (optional; disabled by default via `USE_REDIS=false`)
- **Zerodha Kite Connect App** (`KITE_API_KEY` & `KITE_API_SECRET`) for live market data and Phase 10 live execution

## 1. Configure Environment Variables
Copy `.env.example` to `.env` and fill in your values (never commit `.env`):
```bash
cp .env.example .env
```
Ensure `DEFAULT_TRADING_MODE=paper` and set a strong `LIVE_TRADING_AUTH_PASSPHRASE`.

## 2. Backend Setup
```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux/macOS:
# source .venv/bin/activate

pip install -r requirements.txt
```

### Run Database Migrations
For PostgreSQL (set `DATABASE_URL` and `SYNC_DATABASE_URL` in `.env`) or default SQLite:
```bash
alembic upgrade head
```

### Start FastAPI Backend
```bash
$env:PYTHONPATH="backend"
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

## 3. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173` in your browser.

## 4. Running Tests
```bash
$env:PYTHONPATH="backend"
pytest -v
```
