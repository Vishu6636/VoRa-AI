"""Live SSE event hub emitting stage, notified, delivery, and comment events (§12.2)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from typing import Any


class PostEventBus:
    """In-process async fan-out bus with per-post history replay for SSE clients."""

    def __init__(self, history_limit: int = 64) -> None:
        self._history_limit = history_limit
        self._history: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=self._history_limit)
        )
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)
        self._next_id = 1

    async def publish(
        self,
        post_id: uuid.UUID | str,
        *,
        event: str,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        """Publish a typed event for post_id and notify all connected SSE listeners."""
        key = str(post_id)
        item = {
            "id": str(self._next_id),
            "event": event,
            "data": {**data, "at": data.get("at") or datetime.now(UTC).isoformat()},
        }
        self._next_id += 1
        self._history[key].append(item)
        for q in list(self._subscribers.get(key, set())):
            if q.full():
                with suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait(item)
        return item

    def get_history(self, post_id: uuid.UUID | str) -> list[dict[str, Any]]:
        """Return buffered recent events for a post."""
        return list(self._history.get(str(post_id), ()))

    @asynccontextmanager
    async def subscribe(
        self, post_id: uuid.UUID | str
    ) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        """Register an SSE subscriber queue for post_id and clean up on disconnect."""
        key = str(post_id)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        self._subscribers[key].add(queue)
        try:
            yield queue
        finally:
            subs = self._subscribers.get(key)
            if subs is not None:
                subs.discard(queue)
                if not subs:
                    self._subscribers.pop(key, None)

    def reset(self) -> None:
        """Clear buffered history and subscribers (for tests)."""
        self._history.clear()
        self._subscribers.clear()
        self._next_id = 1


def format_sse_frame(*, event: str, data: dict[str, Any], event_id: str | None = None) -> str:
    """Format a Server-Sent Event frame."""
    lines: list[str] = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    lines.append(f"data: {json.dumps(data, separators=(',', ':'), ensure_ascii=True)}")
    return "\n".join(lines) + "\n\n"


_event_bus = PostEventBus()


def get_post_event_bus() -> PostEventBus:
    """Return global PostEventBus instance."""
    return _event_bus
