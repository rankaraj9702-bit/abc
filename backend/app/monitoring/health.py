"""Monitoring and system health telemetry helpers."""

from __future__ import annotations

from typing import Any

from app.core.orchestrator import TradingOrchestrator
from app.core.types import is_nse_market_hours, utc_now


def build_health_report(orchestrator: TradingOrchestrator) -> dict[str, Any]:
    freshness = orchestrator.market_hub.get_freshness_age_sec()
    return {
        "status": "ok" if not orchestrator.risk_engine.is_emergency_stopped else "emergency_stopped",
        "timestamp": utc_now().isoformat(),
        "mode": orchestrator.mode.value,
        "engine_running": orchestrator.is_running,
        "kite_connected": orchestrator.kite_client.is_connected,
        "nse_market_open": is_nse_market_hours(),
        "feed_source": orchestrator._active_feed_source,
        "market_data_stale": orchestrator.market_hub.is_stale(),
        "market_data_age_sec": None if freshness == float("inf") else round(freshness, 2),
        "open_positions": len(orchestrator.portfolio.open_positions),
    }
