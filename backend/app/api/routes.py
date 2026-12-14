"""FastAPI REST API & WebSocket endpoints for the trading dashboard, config, broker, fees, and backtester."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.backtesting.engine import BacktestConfig
from app.core.config import ExitSettings, FeeAndProfitSettings, RiskSettings, ScannerSettings
from app.core.events import Event
from app.core.orchestrator import TradingOrchestrator
from app.core.types import OrderSide, ProductType, TradingMode, is_nse_market_hours
from app.monitoring.health import build_health_report

router = APIRouter(prefix="/api/v1")


def get_orchestrator(request: Request) -> TradingOrchestrator:
    return request.app.state.orchestrator


class ModeSwitchRequest(BaseModel):
    mode: TradingMode
    confirm_live_acknowledgement: bool = False
    passphrase: str = ""


class EmergencyStopRequest(BaseModel):
    reason: str = "Manual emergency stop from dashboard"


class FeePreviewRequest(BaseModel):
    symbol: str = "TATASTEEL"
    side: OrderSide = OrderSide.BUY
    product: ProductType = ProductType.MIS
    quantity: int = Field(gt=0, default=100)
    entry_price: float = Field(gt=0, default=150.0)
    exit_price: float = Field(gt=0, default=150.75)
    use_live_depth: bool = False


class BacktestRunRequest(BaseModel):
    starting_capital: float = Field(gt=0, default=100_000.0)
    capital_per_trade: float = Field(gt=0, default=20_000.0)
    target_pct: float = Field(gt=0.05, default=0.45)
    stop_loss_pct: float = Field(gt=0.05, default=0.25)
    max_holding_bars: int = Field(ge=1, default=10)
    min_volume_spike_ratio: float = Field(ge=1.0, default=1.5)
    min_momentum_pct: float = Field(ge=0.01, default=0.12)
    base_slippage_pct: float = Field(ge=0.0, default=0.03)


class KiteSessionExchangeRequest(BaseModel):
    request_token: str


class PaperCapitalRequest(BaseModel):
    starting_capital: float = Field(gt=0.0, le=1_000_000_000.0)
    max_capital_deployed: Optional[float] = Field(default=None, gt=0.0)
    max_capital_per_trade: Optional[float] = Field(default=None, gt=0.0)
    max_concurrent_positions: Optional[int] = Field(default=None, ge=1, le=50)
    max_trades_per_day: Optional[int] = Field(default=None, ge=1, le=2000)
    reset_session: bool = True


@router.get("/health")
async def health(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    return build_health_report(orch)


@router.get("/dashboard")
async def get_dashboard(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    return orch.dashboard_snapshot()


@router.post("/engine/start")
async def start_engine(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    try:
        await orch.start_engine()
        return {"started": True, "mode": orch.mode.value}
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/engine/stop")
async def stop_engine(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    await orch.stop_engine()
    return {"stopped": True}


@router.post("/engine/step")
async def step_engine(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    return await orch.step_cycle()


@router.post("/engine/emergency-stop")
async def emergency_stop(
    body: EmergencyStopRequest, orch: TradingOrchestrator = Depends(get_orchestrator)
) -> dict[str, Any]:
    return await orch.emergency_stop(body.reason)


@router.post("/engine/square-off")
async def square_off_all(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    return await orch.square_off_all(pause_engine=False)


@router.post("/engine/emergency-reset")
async def emergency_reset(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    orch.reset_emergency_stop()
    return {"reset": True, "engine_state": orch.risk_engine.engine_state.value}


@router.post("/engine/risk-reset")
async def risk_reset(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    orch.reset_risk_lock()
    return {"reset": True, "engine_state": orch.risk_engine.engine_state.value}


@router.post("/broker/reload-config")
async def broker_reload_config(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    return orch.reload_env_settings()


@router.post("/engine/mode")
async def switch_mode(
    body: ModeSwitchRequest, orch: TradingOrchestrator = Depends(get_orchestrator)
) -> dict[str, Any]:
    try:
        return await orch.switch_mode(
            target_mode=body.mode,
            confirm_live=body.confirm_live_acknowledgement,
            passphrase=body.passphrase,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/config")
async def get_config(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    return {
        "scanner": orch.scanner.settings.model_dump(),
        "risk": orch.risk_engine.settings.model_dump(),
        "fees": orch.fee_calculator.settings.model_dump(),
        "exit": orch.portfolio._exit_settings.model_dump(),
    }


@router.put("/config/scanner")
async def update_scanner_config(
    cfg: ScannerSettings, orch: TradingOrchestrator = Depends(get_orchestrator)
) -> dict[str, Any]:
    orch.update_scanner_config(cfg)
    await orch.persist_configuration("scanner", cfg.model_dump())
    await orch.step_cycle()
    return {"updated": True, "scanner": cfg.model_dump()}


@router.get("/scanner/all")
async def query_all_scanner_stocks(
    q: str = "",
    status: str = "all",
    limit: int = 100,
    offset: int = 0,
    orch: TradingOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    return orch.query_scanner_rows(q=q, status=status, limit=min(500, max(1, limit)), offset=max(0, offset))


@router.put("/config/risk")
async def update_risk_config(
    cfg: RiskSettings, orch: TradingOrchestrator = Depends(get_orchestrator)
) -> dict[str, Any]:
    orch.update_risk_config(cfg)
    await orch.persist_configuration("risk", cfg.model_dump())
    return {"updated": True, "risk": cfg.model_dump()}


@router.put("/config/fees")
async def update_fee_config(
    cfg: FeeAndProfitSettings, orch: TradingOrchestrator = Depends(get_orchestrator)
) -> dict[str, Any]:
    orch.update_fee_config(cfg)
    await orch.persist_configuration("fees", cfg.model_dump())
    return {"updated": True, "fees": cfg.model_dump()}


@router.put("/config/exit")
async def update_exit_config(
    cfg: ExitSettings, orch: TradingOrchestrator = Depends(get_orchestrator)
) -> dict[str, Any]:
    orch.update_exit_config(cfg)
    await orch.persist_configuration("exit", cfg.model_dump())
    return {"updated": True, "exit": cfg.model_dump()}


@router.put("/portfolio/paper-capital")
async def update_paper_capital(
    body: PaperCapitalRequest, orch: TradingOrchestrator = Depends(get_orchestrator)
) -> dict[str, Any]:
    try:
        return await orch.set_paper_capital(
            starting_capital=body.starting_capital,
            max_capital_deployed=body.max_capital_deployed,
            max_capital_per_trade=body.max_capital_per_trade,
            max_concurrent_positions=body.max_concurrent_positions,
            max_trades_per_day=body.max_trades_per_day,
            reset_session=body.reset_session,
        )
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/fees/preview")
async def preview_fees(
    body: FeePreviewRequest, orch: TradingOrchestrator = Depends(get_orchestrator)
) -> dict[str, Any]:
    quote = orch.market_hub.get_quote(body.symbol) if body.use_live_depth else None
    breakdown = orch.fee_calculator.evaluate_trade(
        symbol=body.symbol,
        side=body.side,
        quantity=body.quantity,
        expected_entry_price=body.entry_price,
        expected_exit_price=body.exit_price,
        quote=quote,
        product=body.product,
    )
    return asdict(breakdown)


@router.post("/backtest/run")
async def run_backtest(
    body: BacktestRunRequest, orch: TradingOrchestrator = Depends(get_orchestrator)
) -> dict[str, Any]:
    cfg = BacktestConfig(**body.model_dump())
    return orch.run_backtest(cfg)


@router.get("/broker/status")
async def broker_status(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    return {
        "configured": orch.kite_client.is_configured,
        "connected": orch.kite_client.is_connected,
        "last_error": orch.kite_client.last_error,
    }


@router.get("/broker/login-url")
async def broker_login_url(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    try:
        return {"login_url": orch.kite_client.get_login_url()}
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/broker/session")
async def broker_exchange_token(
    body: KiteSessionExchangeRequest, orch: TradingOrchestrator = Depends(get_orchestrator)
) -> dict[str, Any]:
    try:
        session = await orch.kite_client.complete_login(body.request_token)
        try:
            sync_res = await orch.sync_kite_instruments()
            session.update(sync_res)
            funds = await orch.sync_demat_funds()
            session["available_equity_margin"] = funds
            if orch.mode == TradingMode.LIVE or is_nse_market_hours():
                orch.market_hub.clear_synthetic()
                await orch.start_kite_streaming()
        except Exception:
            pass
        return session
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/broker/account")
async def broker_account(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    try:
        return await orch.get_broker_account_summary()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/broker/sync-instruments")
async def broker_sync_instruments(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    try:
        return await orch.sync_kite_instruments()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/broker/sync-funds")
async def broker_sync_funds(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    try:
        funds = await orch.sync_demat_funds()
        return {"available_equity_margin": funds}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/broker/reconcile")
async def broker_reconcile(orch: TradingOrchestrator = Depends(get_orchestrator)) -> dict[str, Any]:
    return await orch.reconcile_live_state()


@router.get("/broker/callback")
async def broker_callback(
    request_token: Optional[str] = None,
    status: Optional[str] = None,
    orch: TradingOrchestrator = Depends(get_orchestrator),
) -> HTMLResponse:
    if not request_token or status != "success":
        raise HTTPException(status_code=400, detail="Kite login callback missing request_token or unsuccessful.")
    try:
        session = await orch.kite_client.complete_login(request_token)
        try:
            await orch.sync_kite_instruments()
            await orch.sync_demat_funds()
            if orch.mode == TradingMode.LIVE or is_nse_market_hours():
                orch.market_hub.clear_synthetic()
                await orch.start_kite_streaming()
        except Exception:
            pass
        user_label = session.get("user_name") or session.get("user_id") or "Zerodha Account"
        return HTMLResponse(
            content=(
                "<html><body style='font-family:sans-serif;background:#020617;color:#f8fafc;padding:40px;'>"
                f"<h2>Zerodha Kite Connect Authenticated ({user_label})</h2>"
                "<p>Daily access token cached and NSE instruments synchronized. You may close this tab and return to the dashboard.</p>"
                "<p><a href='http://127.0.0.1:5173/' style='color:#34d399;'>Return to Trading Dashboard</a></p>"
                "</body></html>"
            )
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.websocket("/ws/dashboard")
async def dashboard_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    orch: TradingOrchestrator = websocket.app.state.orchestrator
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=10)

    async def on_state(event: Event) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        await queue.put(event.payload)

    orch.event_bus.subscribe("state_update", on_state)
    try:
        await websocket.send_json(orch.dashboard_snapshot())
        while True:
            payload = await queue.get()
            await websocket.send_json(payload)
    except WebSocketDisconnect:
        pass
    finally:
        orch.event_bus.unsubscribe("state_update", on_state)
