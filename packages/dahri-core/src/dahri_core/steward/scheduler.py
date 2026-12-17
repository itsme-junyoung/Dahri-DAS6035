"""Background `StewardScheduler`: 60s ticks, `steward_reload_event` wake-ups, daily compaction.

The scheduler is transport-agnostic: Wave 1D/2 pass `on_tick: Callable[[], Awaitable[None]]`
(which runs the sampler in `asyncio.to_thread`, forwarding `scheduler.stop_event` for
cooperative cancellation). Retention compaction runs at most once per local calendar day.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime

from dahri_core.steward.contracts import Clock, StewardStore, SystemClock

logger = logging.getLogger(__name__)

TICK_INTERVAL_S = 60.0

TickFn = Callable[[], Awaitable[None]]
CompactFn = Callable[[datetime], object]


class StewardScheduler:
    """Single asyncio task looping: compaction (daily) -> `on_tick` -> wait(tick | reload)."""

    def __init__(
        self,
        on_tick: TickFn,
        *,
        reload_event: asyncio.Event | None = None,
        clock: Clock | None = None,
        tick_interval_s: float = TICK_INTERVAL_S,
        store: StewardStore | None = None,
        compact: CompactFn | None = None,
        is_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self._on_tick = on_tick
        self._reload_event = reload_event if reload_event is not None else asyncio.Event()
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._tick_interval_s = tick_interval_s
        if compact is None and store is not None:
            compact = store.compact_samples
        self._compact = compact
        self._is_enabled = is_enabled
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self._wake = asyncio.Event()
        # Thread-safe flag forwarded into `sample_due(stop_event=...)` for cooperative shutdown.
        self.stop_event = threading.Event()
        self.last_tick_at: datetime | None = None
        self.last_compaction_day: date | None = None
        self.tick_count = 0

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def reload_event(self) -> asyncio.Event:
        return self._reload_event

    def start(self) -> asyncio.Task[None]:
        if self.running:
            assert self._task is not None
            return self._task
        self._stopping = False
        self.stop_event.clear()
        self._wake = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name="dahri-steward-scheduler")
        return self._task

    async def stop(self, *, timeout_s: float = 10.0) -> None:
        self._stopping = True
        self.stop_event.set()
        self._wake.set()
        task = self._task
        if task is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout_s)
        except TimeoutError:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        except asyncio.CancelledError:
            pass
        finally:
            self._task = None

    def _enabled(self) -> bool:
        if self._is_enabled is None:
            return True
        try:
            return bool(self._is_enabled())
        except Exception:
            logger.exception("steward is_enabled check failed; treating as disabled")
            return False

    async def maybe_compact(self) -> bool:
        """Run store compaction once per local calendar day. Returns True when it ran."""
        if self._compact is None:
            return False
        now_local = self._clock.now()
        today = now_local.date()
        if self.last_compaction_day == today:
            return False
        try:
            await asyncio.to_thread(self._compact, now_local.astimezone(UTC))
        except Exception:
            logger.exception("steward daily compaction failed")
            return False
        self.last_compaction_day = today
        return True

    async def run_once(self) -> bool:
        """One scheduler iteration (compaction + tick). Returns False when disabled."""
        if not self._enabled():
            return False
        await self.maybe_compact()
        try:
            await self._on_tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("steward tick failed")
        self.last_tick_at = self._clock.now()
        self.tick_count += 1
        return True

    async def _wait_next(self) -> None:
        reload_wait = asyncio.create_task(self._reload_event.wait())
        stop_wait = asyncio.create_task(self._wake.wait())
        try:
            await asyncio.wait(
                {reload_wait, stop_wait},
                timeout=self._tick_interval_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for t in (reload_wait, stop_wait):
                if not t.done():
                    t.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await t
        if self._reload_event.is_set():
            self._reload_event.clear()

    async def _run(self) -> None:
        while not self._stopping:
            await self.run_once()
            if self._stopping:
                break
            await self._wait_next()


__all__ = ["TICK_INTERVAL_S", "StewardScheduler"]
