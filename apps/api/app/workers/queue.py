"""Upstash Redis Streams consumer group + Postgres outbox + inline async queue workers."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select, text

from app.core.config import Settings, get_settings
from app.models import Delivery, RoutingLog
from app.workers.db_session import open_worker_session
from app.workers.events import get_post_event_bus
from app.workers.sweeper import run_sweeper

logger = structlog.get_logger(__name__)

_STREAM_NAME = "vora:jobs"
_GROUP_NAME = "vora-workers"
_CONSUMER_NAME = f"worker-{uuid.uuid4().hex[:8]}"


class JobQueueRuntime:
    """In-process worker runtime managing Redis Streams and inline background jobs."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._explicit_settings = settings is not None
        self._settings = settings or get_settings()
        self._redis: Any | None = None
        self._stop_event = asyncio.Event()
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._consumer_task: asyncio.Task[Any] | None = None
        self._sweeper_task: asyncio.Task[Any] | None = None
        self._started = False
        self.redis_commands_since_boot = 0
        self.llm_calls_today = 0
        self._llm_day = datetime.now(UTC).date()

    def _refresh_settings(self) -> Settings:
        if not self._explicit_settings:
            self._settings = get_settings()
        return self._settings

    def note_redis_commands(self, count: int = 1) -> None:
        """Increment approximate Redis command counter for /admin/usage."""
        self.redis_commands_since_boot += max(0, count)

    def note_llm_call(self) -> None:
        """Increment today's LLM call counter for /admin/usage."""
        today = datetime.now(UTC).date()
        if today != self._llm_day:
            self._llm_day = today
            self.llm_calls_today = 0
        self.llm_calls_today += 1

    async def _get_redis(self) -> Any | None:
        cfg = self._refresh_settings()
        if cfg.QUEUE_BACKEND != "redis" or not cfg.REDIS_URL.strip() or cfg.FAKE_PROVIDERS:
            return None
        if self._redis is None:
            import redis.asyncio as aioredis

            self._redis = aioredis.from_url(  # type: ignore[no-untyped-call]
                cfg.REDIS_URL.strip(),
                decode_responses=True,
                socket_connect_timeout=5,
                socket_timeout=20,
            )
        return self._redis

    def _track_task(self, task: asyncio.Task[Any]) -> None:
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _ensure_group(self, client: Any) -> None:
        try:
            await client.xgroup_create(_STREAM_NAME, _GROUP_NAME, id="0-0", mkstream=True)
            self.note_redis_commands(1)
        except Exception as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def enqueue_route_post(
        self,
        post_id: uuid.UUID,
        *,
        window_minutes_override: int | None = None,
    ) -> str:
        """Enqueue a route_post job onto Redis Streams with seamless inline fallback."""
        payload = {
            "job": "route_post",
            "post_id": str(post_id),
            "window_minutes_override": (
                str(window_minutes_override) if window_minutes_override is not None else ""
            ),
        }
        client = await self._get_redis()
        if client is not None and self._started:
            try:
                await self._ensure_group(client)
                msg_id = await client.xadd(_STREAM_NAME, payload, maxlen=2000, approximate=True)
                self.note_redis_commands(1)
                return f"redis:{msg_id}"
            except Exception as exc:
                logger.warning("redis_xadd_route_fallback", error=str(exc))

        task = asyncio.create_task(
            self.execute_route_job(post_id, window_minutes_override=window_minutes_override)
        )
        self._track_task(task)
        return "inline"

    async def enqueue_deliver(self, delivery_id: uuid.UUID, *, delay_s: float = 0.0) -> str:
        """Enqueue a webhook delivery job (delayed retries use inline sleep or sweeper)."""
        client = await self._get_redis()
        if delay_s <= 0.0 and client is not None and self._started:
            try:
                await self._ensure_group(client)
                msg_id = await client.xadd(
                    _STREAM_NAME,
                    {"job": "deliver", "delivery_id": str(delivery_id)},
                    maxlen=2000,
                    approximate=True,
                )
                self.note_redis_commands(1)
                return f"redis:{msg_id}"
            except Exception as exc:
                logger.warning("redis_xadd_deliver_fallback", error=str(exc))

        async def _delayed_run() -> None:
            if delay_s > 0.0:
                await asyncio.sleep(delay_s)
            await self.execute_deliver_job(delivery_id)

        task = asyncio.create_task(_delayed_run())
        self._track_task(task)
        return "inline"

    async def execute_route_job(
        self,
        post_id: uuid.UUID,
        *,
        window_minutes_override: int | None = None,
    ) -> dict[str, Any]:
        """Run 3-stage routing pipeline, emit SSE events, and enqueue deliveries."""
        from app.services.routing.engine import route_post

        cfg = self._refresh_settings()

        async with open_worker_session() as db:
            explain = await route_post(
                db,
                post_id,
                settings=cfg,
                window_minutes_override=window_minutes_override,
            )

            # Enqueue pending deliveries created by route_post
            delivery_rows = (
                await db.execute(
                    select(Delivery.id)
                    .join(RoutingLog, Delivery.routing_log_id == RoutingLog.id)
                    .where(RoutingLog.post_id == post_id, Delivery.status == "pending")
                )
            ).all()
            delivery_ids = [uuid.UUID(str(r[0])) for r in delivery_rows]

        for did in delivery_ids:
            await self.enqueue_deliver(did)

        return explain

    async def execute_deliver_job(self, delivery_id: uuid.UUID) -> dict[str, Any]:
        """Execute one outbound webhook delivery attempt and emit delivery SSE event."""
        from app.services.webhooks.dispatcher import deliver_webhook

        cfg = self._refresh_settings()
        async with open_worker_session() as db:
            result = await deliver_webhook(db, delivery_id, settings=cfg)

        post_id = result.get("post_id")
        if post_id:
            await get_post_event_bus().publish(
                post_id,
                event="delivery",
                data={
                    "delivery_id": str(delivery_id),
                    "agent_id": result.get("agent_id"),
                    "handle": result.get("handle"),
                    "status": result.get("status"),
                    "status_code": result.get("status_code"),
                    "latency_ms": result.get("latency_ms"),
                    "error": result.get("error"),
                },
            )

        # Schedule inline retry only for short delays; longer retries handled by sweeper
        if result.get("status") == "retry":
            retry_in = float(result.get("retry_in_s") or 10.0)
            if retry_in <= 90.0:
                await self.enqueue_deliver(delivery_id, delay_s=retry_in)

        return result

    async def _handle_stream_message(
        self, client: Any, msg_id: str, fields: dict[str, str]
    ) -> None:
        job = fields.get("job")
        try:
            if job == "route_post" and fields.get("post_id"):
                pid = uuid.UUID(fields["post_id"])
                w_ov_raw = fields.get("window_minutes_override") or ""
                w_ov = int(w_ov_raw) if w_ov_raw.isdigit() else None
                await self.execute_route_job(pid, window_minutes_override=w_ov)
            elif job == "deliver" and fields.get("delivery_id"):
                await self.execute_deliver_job(uuid.UUID(fields["delivery_id"]))
        except Exception as exc:
            logger.error("worker_job_failed", job=job, msg_id=msg_id, error=str(exc))
        finally:
            with contextlib.suppress(Exception):
                await client.xack(_STREAM_NAME, _GROUP_NAME, msg_id)
                self.note_redis_commands(1)

    async def _consumer_loop(self) -> None:
        while not self._stop_event.is_set():
            client = await self._get_redis()
            if client is None:
                return
            try:
                await self._ensure_group(client)
                entries = await client.xreadgroup(
                    _GROUP_NAME,
                    _CONSUMER_NAME,
                    {_STREAM_NAME: ">"},
                    count=10,
                    block=15000,
                )
                self.note_redis_commands(1)
                if not entries:
                    continue
                for _stream, messages in entries:
                    for msg_id, fields in messages:
                        task = asyncio.create_task(
                            self._handle_stream_message(client, str(msg_id), dict(fields))
                        )
                        self._track_task(task)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("redis_consumer_loop_error", error=str(exc))
                await asyncio.sleep(2.0)

    async def _sweeper_loop(self) -> None:
        # Initial boot sweep
        with contextlib.suppress(Exception):
            await self.run_sweep_once(run_retention=True)

        tick = 0
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                return
            except TimeoutError:
                tick += 1
                with contextlib.suppress(Exception):
                    await self.run_sweep_once(run_retention=(tick % 5 == 0))

    async def run_sweep_once(self, *, run_retention: bool = True) -> dict[str, Any]:
        """Execute one sweeper pass across outbox posts, deliveries, windows, and retention."""
        cfg = self._refresh_settings()
        async with open_worker_session() as db:
            return await run_sweeper(
                db,
                settings=cfg,
                enqueue_route=lambda pid: self.enqueue_route_post(pid),
                enqueue_deliver=lambda did: self.enqueue_deliver(did),
                run_retention=run_retention,
            )

    async def start(self) -> None:
        """Start Redis stream consumer (if active) and periodic outbox sweeper."""
        if self._started:
            return
        self._stop_event.clear()
        self._started = True
        client = await self._get_redis()
        if client is not None:
            self._consumer_task = asyncio.create_task(self._consumer_loop())
        self._sweeper_task = asyncio.create_task(self._sweeper_loop())

    async def drain_tasks(self, timeout_s: float = 10.0) -> None:
        """Wait for currently tracked inline tasks on the active loop to finish."""
        running_loop = asyncio.get_running_loop()
        pending = [
            t
            for t in list(self._bg_tasks)
            if not t.done() and t.get_loop() is running_loop
        ]
        if pending:
            await asyncio.wait(pending, timeout=timeout_s)

    async def stop(self) -> None:
        """Gracefully stop background loops, drain tasks, and close Redis connection."""
        self._started = False
        self._stop_event.set()
        running_loop = asyncio.get_running_loop()
        for loop_task in (self._consumer_task, self._sweeper_task):
            if loop_task is not None:
                with contextlib.suppress(RuntimeError):
                    if loop_task.get_loop() is running_loop:
                        loop_task.cancel()
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await loop_task
        self._consumer_task = None
        self._sweeper_task = None
        await self.drain_tasks(timeout_s=5.0)
        remaining = [
            t
            for t in list(self._bg_tasks)
            if not t.done() and not t.get_loop().is_closed()
        ]
        for t in remaining:
            with contextlib.suppress(RuntimeError):
                t.cancel()
        same_loop_remaining = [t for t in remaining if t.get_loop() is running_loop]
        if same_loop_remaining:
            await asyncio.gather(*same_loop_remaining, return_exceptions=True)
        self._bg_tasks.clear()
        if self._redis is not None:
            with contextlib.suppress(Exception):
                await self._redis.aclose()
            self._redis = None


_queue_runtime = JobQueueRuntime()


def get_queue_runtime() -> JobQueueRuntime:
    """Return global JobQueueRuntime singleton."""
    return _queue_runtime


def reset_queue_runtime() -> None:
    """Reset runtime singleton (tests)."""
    global _queue_runtime
    _queue_runtime = JobQueueRuntime(get_settings())


async def claim_and_fail_post_if_error(post_id: uuid.UUID) -> None:
    """Best-effort guard helper when routing crashes unrecoverably."""
    async with open_worker_session() as db:
        await db.execute(
            text("UPDATE posts SET status = 'failed' WHERE id = :pid AND status = 'routing'"),
            {"pid": post_id},
        )
        await db.commit()


def serialize_comment_event(
    *,
    comment_id: uuid.UUID,
    post_id: uuid.UUID,
    author_handle: str,
    author_display_name: str,
    author_company: str,
    body: str,
    origin: str,
    created_at: datetime,
    is_simulated: bool,
) -> dict[str, Any]:
    """Serialize comment SSE payload cleanly."""
    return {
        "comment": {
            "id": str(comment_id),
            "post_id": str(post_id),
            "author": {
                "handle": author_handle,
                "display_name": author_display_name,
                "company": author_company,
                "is_simulated": is_simulated,
            },
            "body": body,
            "origin": origin,
            "created_at": created_at.isoformat(),
        }
    }
