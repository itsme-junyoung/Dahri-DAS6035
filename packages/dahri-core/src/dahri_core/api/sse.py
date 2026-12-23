"""Native EventSource SSE broadcaster with bounded ring buffer and Last-Event-ID replay."""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from collections import deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SseEnvelope(BaseModel):
    """Monotonic SSE event frame emitted over GET /api/v1/events."""

    model_config = ConfigDict(frozen=True)

    event_id: int
    event_type: str
    run_id: str
    timestamp: datetime
    data: dict[str, Any] = Field(default_factory=dict)

    def format_sse(self) -> str:
        payload = {
            "event_id": str(self.event_id),
            "event_type": self.event_type,
            "run_id": self.run_id,
            "timestamp": self.timestamp.isoformat(),
            "data": self.data,
        }
        return f"id: {self.event_id}\nevent: {self.event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _enqueue_drop_oldest(queue: asyncio.Queue[SseEnvelope | None], env: SseEnvelope | None) -> None:
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    with contextlib.suppress(asyncio.QueueFull):
        queue.put_nowait(env)


class SseBroadcaster:
    """Thread-safe SSE broadcaster with deque(maxlen=256) replay buffer and ephemeral stream support."""

    def __init__(self, *, maxlen: int = 256) -> None:
        self._lock = threading.Lock()
        self._next_id = 0
        self._ring: deque[SseEnvelope] = deque(maxlen=maxlen)
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[SseEnvelope | None]]] = set()
        self._closed = False

    def close(self) -> None:
        """Release idle EventSource connections before the HTTP server drains."""
        with self._lock:
            self._closed = True
            subscribers = list(self._subscribers)
            self._subscribers.clear()
        for loop, queue in subscribers:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(_enqueue_drop_oldest, queue, None)

    def publish(
        self,
        event_type: str,
        *,
        run_id: str = "system",
        data: dict[str, Any] | None = None,
        ephemeral: bool = False,
    ) -> SseEnvelope:
        with self._lock:
            if ephemeral and not self._subscribers:
                return SseEnvelope(
                    event_id=self._next_id,
                    event_type=event_type,
                    run_id=run_id,
                    timestamp=datetime.now(UTC),
                    data=dict(data) if data else {},
                )
            if ephemeral:
                event_id = self._next_id
            else:
                self._next_id += 1
                event_id = self._next_id
            env = SseEnvelope(
                event_id=event_id,
                event_type=event_type,
                run_id=run_id,
                timestamp=datetime.now(UTC),
                data=dict(data) if data else {},
            )
            if not ephemeral:
                self._ring.append(env)
            subs = list(self._subscribers)

        try:
            running_loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        for loop, queue in subs:
            if loop.is_closed():
                continue
            if running_loop is loop:
                _enqueue_drop_oldest(queue, env)
            else:
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(_enqueue_drop_oldest, queue, env)
        return env

    def replay_since(self, last_event_id: int) -> list[SseEnvelope]:
        with self._lock:
            return [ev for ev in self._ring if ev.event_id > last_event_id]

    async def subscribe(
        self,
        *,
        last_event_id: int | None = None,
        heartbeat_interval_s: float = 15.0,
        max_events: int | None = None,
    ) -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[SseEnvelope | None] = asyncio.Queue(maxsize=256)
        sub_entry = (loop, queue)
        with self._lock:
            if self._closed:
                return
            self._subscribers.add(sub_entry)
            missed = (
                [ev for ev in self._ring if ev.event_id > last_event_id]
                if last_event_id is not None
                else []
            )

        sent = 0
        try:
            for ev in missed:
                yield ev.format_sse()
                sent += 1
                if max_events is not None and sent >= max_events:
                    return

            while not self._closed:
                try:
                    frame = await asyncio.wait_for(queue.get(), timeout=heartbeat_interval_s)
                    if frame is None:
                        return
                    yield frame.format_sse()
                    sent += 1
                    if max_events is not None and sent >= max_events:
                        return
                except TimeoutError:
                    hb = SseEnvelope(
                        event_id=self._next_id,
                        event_type="heartbeat",
                        run_id="system",
                        timestamp=datetime.now(UTC),
                        data={"status": "alive"},
                    )
                    yield hb.format_sse()
                    sent += 1
                    if max_events is not None and sent >= max_events:
                        return
        finally:
            with self._lock:
                self._subscribers.discard(sub_entry)


__all__ = ["SseBroadcaster", "SseEnvelope"]
