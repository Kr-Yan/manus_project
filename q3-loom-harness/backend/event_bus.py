"""Async event bus for real-time SSE push alongside SQLite event persistence."""

from __future__ import annotations

import asyncio
from typing import Any


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def publish(self, event: dict[str, Any]) -> None:
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # Drain one slot and push overflow sentinel so SSE stream disconnects & replays cleanly
                try:
                    q.get_nowait()
                    q.put_nowait({"__overflow__": True})
                except Exception:
                    pass
                stale.append(q)
        for q in stale:
            self._subscribers.discard(q)
