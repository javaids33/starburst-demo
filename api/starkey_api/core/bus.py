"""In-process event bus: at-most-once, never blocks the publisher.

    ctx.bus.publish("catalog.changed", {"name": "lake", "action": "create"})

    async for evt in ctx.bus.subscribe("query.completed"):   # in a worker
        ...

    @bus.on("run.finished")                                  # handler task started by the app
    async def handle(evt): ...

Every subscriber has its own Queue(10000); when it is full the event is dropped for that subscriber and a warning
is logged. Durable consumers must use watermarks/tables, not the bus. Payloads are shared dicts: treat them as
read-only.

FROZEN topics: query.created, query.completed, run.finished, incident.opened, incident.resolved, schedule.fired,
catalog.changed, tag.changed, team.changed.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger("starkey.bus")

TOPICS = frozenset(
    {
        "query.created",
        "query.completed",
        "run.finished",
        "incident.opened",
        "incident.resolved",
        "schedule.fired",
        "catalog.changed",
        "tag.changed",
        "team.changed",
    }
)

DEFAULT_QUEUE_SIZE = 10000
Handler = Callable[[dict[str, Any]], Awaitable[Any] | Any]


class Subscription:
    """Async iterator over one topic. Registered on creation, so nothing published afterwards is missed."""

    def __init__(self, bus: EventBus, topic: str, maxsize: int):
        self.bus = bus
        self.topic = topic
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize)
        self.dropped = 0
        self.closed = False

    def __aiter__(self) -> Subscription:
        return self

    async def __anext__(self) -> dict[str, Any]:
        if self.closed and self.queue.empty():
            raise StopAsyncIteration
        return await self.queue.get()

    async def get(self, timeout: float | None = None) -> dict[str, Any]:
        if timeout is None:
            return await self.queue.get()
        return await asyncio.wait_for(self.queue.get(), timeout)

    def close(self) -> None:
        self.closed = True
        self.bus._remove(self)

    async def __aenter__(self) -> Subscription:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        self.close()


class EventBus:
    def __init__(self, *, queue_size: int = DEFAULT_QUEUE_SIZE, record: bool = False):
        self.queue_size = queue_size
        self._subs: dict[str, list[Subscription]] = {}
        self._handlers: list[tuple[str, Handler]] = []
        self._handler_tasks: list[asyncio.Task[Any]] = []
        self._started = False
        self.record = record
        self.history: list[tuple[str, dict[str, Any]]] = []  # only filled when record=True (tests)
        self.dropped = 0

    # --- publishing ---
    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        """Deliver to every current subscriber without blocking. Full queues drop the event (with a warning)."""
        if topic not in TOPICS:
            log.debug("publish on non-frozen topic %s", topic)
        if self.record:
            self.history.append((topic, payload))
        for sub in list(self._subs.get(topic, ())):
            try:
                sub.queue.put_nowait(payload)
            except asyncio.QueueFull:
                sub.dropped += 1
                self.dropped += 1
                if sub.dropped == 1 or sub.dropped % 1000 == 0:
                    log.warning(
                        "bus: subscriber queue full on %s, dropped %d event(s) for this subscriber",
                        topic,
                        sub.dropped,
                    )

    # --- subscribing ---
    def subscribe(self, topic: str, *, maxsize: int | None = None) -> Subscription:
        sub = Subscription(self, topic, maxsize or self.queue_size)
        self._subs.setdefault(topic, []).append(sub)
        return sub

    def _remove(self, sub: Subscription) -> None:
        subs = self._subs.get(sub.topic)
        if subs and sub in subs:
            subs.remove(sub)

    def subscriber_count(self, topic: str) -> int:
        return len(self._subs.get(topic, ()))

    def on(self, topic: str) -> Callable[[Handler], Handler]:
        """Decorator: run `handler(payload)` for every event on `topic` (in its own task; errors are logged)."""

        def deco(fn: Handler) -> Handler:
            self._handlers.append((topic, fn))
            if self._started:
                self._start_handler(topic, fn)
            return fn

        return deco

    def _start_handler(self, topic: str, fn: Handler) -> None:
        sub = self.subscribe(topic)

        async def loop() -> None:
            try:
                async for evt in sub:
                    try:
                        res = fn(evt)
                        if inspect.isawaitable(res):
                            await res
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        log.exception("bus handler %s for %s failed", getattr(fn, "__name__", fn), topic)
            finally:
                sub.close()

        self._handler_tasks.append(asyncio.create_task(loop(), name=f"bus:{topic}:{getattr(fn, '__name__', 'h')}"))

    async def start(self) -> None:
        """Start handler tasks for every @on handler (called by the app lifespan)."""
        if self._started:
            return
        self._started = True
        for topic, fn in self._handlers:
            self._start_handler(topic, fn)

    async def stop(self) -> None:
        for t in self._handler_tasks:
            t.cancel()
        for t in self._handler_tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self._handler_tasks.clear()
        self._started = False

    # --- test helpers ---
    def published(self, topic: str | None = None) -> list[dict[str, Any]]:
        return [p for t, p in self.history if topic is None or t == topic]


# Alias used in docs.
Bus = EventBus
