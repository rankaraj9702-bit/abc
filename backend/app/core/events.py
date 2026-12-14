"""Async in-process pub/sub event bus for decoupling market data, strategy, risk, and WebSocket UI."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable

from app.core.types import utc_now

EventHandler = Callable[["Event"], Awaitable[None]]


@dataclass(slots=True)
class Event:
    topic: str
    payload: dict[str, Any]
    timestamp: datetime = field(default_factory=utc_now)


class EventBus:
    """Lightweight async event dispatcher with non-blocking broadcast."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)

    def subscribe(self, topic: str, handler: EventHandler) -> None:
        if handler not in self._subscribers[topic]:
            self._subscribers[topic].append(handler)

    def unsubscribe(self, topic: str, handler: EventHandler) -> None:
        if handler in self._subscribers[topic]:
            self._subscribers[topic].remove(handler)

    async def publish(self, topic: str, payload: dict[str, Any]) -> None:
        event = Event(topic=topic, payload=payload)
        handlers = list(self._subscribers.get(topic, [])) + list(self._subscribers.get("*", []))
        if not handlers:
            return
        await asyncio.gather(*(h(event) for h in handlers), return_exceptions=True)
