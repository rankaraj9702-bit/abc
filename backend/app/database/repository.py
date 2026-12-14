"""Async database repository helpers for auditable trading persistence."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.types import utc_now
from app.database.models import (
    BrokerageCalculation,
    ConfigurationRecord,
    DailyPerformance,
    Execution,
    Instrument,
    MarketSnapshot,
    Order,
    Position,
    RiskEvent,
    SystemLog,
    TradingSignal,
    Transaction,
)


class TradingRepository:
    """Encapsulates persistence operations for auditability and clean separation."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert_instrument(self, data: dict[str, Any]) -> Instrument:
        stmt = select(Instrument).where(Instrument.instrument_token == data["instrument_token"])
        res = await self.session.execute(stmt)
        inst = res.scalar_one_or_none()
        if inst is None:
            inst = Instrument(**data)
            self.session.add(inst)
        else:
            for key, value in data.items():
                setattr(inst, key, value)
            inst.updated_at = utc_now()
        await self.session.flush()
        return inst

    async def save_snapshot(self, data: dict[str, Any]) -> MarketSnapshot:
        snap = MarketSnapshot(**data)
        self.session.add(snap)
        await self.session.flush()
        return snap

    async def save_signal(self, data: dict[str, Any]) -> TradingSignal:
        sig = TradingSignal(**data)
        self.session.add(sig)
        await self.session.flush()
        return sig

    async def save_brokerage_calculation(self, data: dict[str, Any]) -> BrokerageCalculation:
        calc = BrokerageCalculation(**data)
        self.session.add(calc)
        await self.session.flush()
        return calc

    async def create_order(self, data: dict[str, Any]) -> Order:
        order = Order(**data)
        self.session.add(order)
        await self.session.flush()
        return order

    async def get_order_by_client_id(self, client_order_id: str) -> Order | None:
        stmt = select(Order).where(Order.client_order_id == client_order_id)
        res = await self.session.execute(stmt)
        return res.scalar_one_or_none()

    async def record_execution(self, data: dict[str, Any]) -> Execution:
        exe = Execution(**data)
        self.session.add(exe)
        await self.session.flush()
        return exe

    async def save_position(self, data: dict[str, Any]) -> Position:
        stmt = select(Position).where(Position.position_id == data["position_id"])
        res = await self.session.execute(stmt)
        pos = res.scalar_one_or_none()
        if pos is None:
            pos = Position(**data)
            self.session.add(pos)
        else:
            for key, value in data.items():
                setattr(pos, key, value)
        await self.session.flush()
        return pos

    async def record_transaction(self, data: dict[str, Any]) -> Transaction:
        tx = Transaction(**data)
        self.session.add(tx)
        await self.session.flush()
        return tx

    async def log_risk_event(
        self,
        event_type: str,
        severity: str,
        message: str,
        symbol: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> RiskEvent:
        evt = RiskEvent(
            event_type=event_type,
            severity=severity,
            symbol=symbol,
            message=message,
            metadata_json=metadata or {},
        )
        self.session.add(evt)
        await self.session.flush()
        return evt

    async def log_system_event(
        self,
        component: str,
        level: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> SystemLog:
        entry = SystemLog(
            component=component,
            level=level,
            message=message,
            details_json=details or {},
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def upsert_daily_performance(
        self, trade_date: date, mode: str, metrics: dict[str, Any]
    ) -> DailyPerformance:
        stmt = select(DailyPerformance).where(
            DailyPerformance.trade_date == trade_date,
            DailyPerformance.mode == mode,
        )
        res = await self.session.execute(stmt)
        perf = res.scalar_one_or_none()
        if perf is None:
            perf = DailyPerformance(trade_date=trade_date, mode=mode, **metrics)
            self.session.add(perf)
        else:
            for key, value in metrics.items():
                setattr(perf, key, value)
        await self.session.flush()
        return perf

    async def save_configuration(
        self, config_key: str, config_json: dict[str, Any], updated_by: str = "user"
    ) -> ConfigurationRecord:
        stmt = select(ConfigurationRecord).where(ConfigurationRecord.config_key == config_key)
        res = await self.session.execute(stmt)
        rec = res.scalar_one_or_none()
        if rec is None:
            rec = ConfigurationRecord(
                config_key=config_key, config_json=config_json, updated_by=updated_by
            )
            self.session.add(rec)
        else:
            rec.config_json = config_json
            rec.updated_by = updated_by
            rec.updated_at = utc_now()
        await self.session.flush()
        return rec

    async def get_all_configurations(self) -> dict[str, dict[str, Any]]:
        stmt = select(ConfigurationRecord)
        res = await self.session.execute(stmt)
        return {rec.config_key: dict(rec.config_json or {}) for rec in res.scalars().all()}

    async def list_recent_transactions(self, limit: int = 100) -> list[Transaction]:
        stmt = select(Transaction).order_by(desc(Transaction.created_at)).limit(limit)
        res = await self.session.execute(stmt)
        return list(res.scalars().all())

    async def list_recent_risk_events(self, limit: int = 50) -> list[RiskEvent]:
        stmt = select(RiskEvent).order_by(desc(RiskEvent.created_at)).limit(limit)
        res = await self.session.execute(stmt)
        return list(res.scalars().all())
