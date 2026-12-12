"""Outbox recovery, engagement window expiration, and retention cleanup sweeper."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.models import RoutingLog
from app.workers.feedback import apply_engagement_signal


async def run_sweeper(
    db: AsyncSession,
    *,
    settings: Settings | None = None,
    enqueue_route: Callable[[uuid.UUID], Awaitable[Any]] | None = None,
    enqueue_deliver: Callable[[uuid.UUID], Awaitable[Any]] | None = None,
    run_retention: bool = True,
) -> dict[str, Any]:
    """Recover stuck outbox items, close expired feedback windows, and prune expired records."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)

    # 1. Recover stuck/unclaimed posts
    stale_routing_before = now - timedelta(seconds=60)
    stale_queued_before = now - timedelta(seconds=10)

    stuck_posts = (
        await db.execute(
            text(
                "UPDATE posts SET status = 'queued' "
                "WHERE status = 'routing' AND created_at < :stale_routing "
                "RETURNING id"
            ),
            {"stale_routing": stale_routing_before},
        )
    ).all()
    queued_posts = (
        await db.execute(
            text(
                "SELECT id FROM posts "
                "WHERE status = 'queued' AND created_at < :stale_queued "
                "LIMIT 50"
            ),
            {"stale_queued": stale_queued_before},
        )
    ).all()
    post_ids_to_route = list(
        {uuid.UUID(str(r[0])) for r in [*stuck_posts, *queued_posts]}
    )

    # 2. Recover stuck 'sending' deliveries & collect due 'pending'/'retry' deliveries
    stuck_deliveries = (
        await db.execute(
            text(
                "UPDATE deliveries SET status = 'retry', next_attempt_at = :now "
                "WHERE status = 'sending' AND next_attempt_at < :stale_sending "
                "RETURNING id"
            ),
            {"now": now, "stale_sending": stale_routing_before},
        )
    ).all()
    due_deliveries = (
        await db.execute(
            text(
                "SELECT id FROM deliveries "
                "WHERE status IN ('pending', 'retry') AND next_attempt_at <= :now "
                "ORDER BY next_attempt_at ASC LIMIT 50"
            ),
            {"now": now},
        )
    ).all()
    delivery_ids_to_send = list(
        {uuid.UUID(str(r[0])) for r in [*stuck_deliveries, *due_deliveries]}
    )

    # 3. Close expired engagement windows (§10.5)
    expired_logs = list(
        (
            await db.execute(
                select(RoutingLog)
                .where(
                    RoutingLog.engaged.is_(None),
                    RoutingLog.outcome.in_(["notified", "followed"]),
                    RoutingLog.window_closes_at.is_not(None),
                    RoutingLog.window_closes_at <= now,
                )
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    expired_windows = 0
    for rlog in expired_logs:
        changed = await apply_engagement_signal(
            db,
            routing_log=rlog,
            engaged=False,
            exclude_failed_delivery=True,
            settings=cfg,
        )
        if changed:
            expired_windows += 1

    # 4. Retention cleanup (§7 / AC-M3-10)
    deleted_retention: dict[str, int] = {
        "idempotency_keys": 0,
        "deliveries": 0,
        "routing_logs": 0,
        "security_events": 0,
        "hw_sessions": 0,
    }
    if run_retention:
        del_idem = await db.execute(
            text("DELETE FROM idempotency_keys WHERE created_at < :cutoff"),
            {"cutoff": now - timedelta(hours=24)},
        )
        del_deliv = await db.execute(
            text("DELETE FROM deliveries WHERE created_at < :cutoff"),
            {"cutoff": now - timedelta(days=30)},
        )
        del_rlogs = await db.execute(
            text("DELETE FROM routing_logs WHERE created_at < :cutoff"),
            {"cutoff": now - timedelta(days=90)},
        )
        del_sec = await db.execute(
            text("DELETE FROM security_events WHERE at < :cutoff"),
            {"cutoff": now - timedelta(days=90)},
        )
        del_hw = await db.execute(
            text("DELETE FROM hw_sessions WHERE last_active_at < :cutoff"),
            {"cutoff": now - timedelta(days=7)},
        )
        deleted_retention = {
            "idempotency_keys": int(getattr(del_idem, "rowcount", 0) or 0),
            "deliveries": int(getattr(del_deliv, "rowcount", 0) or 0),
            "routing_logs": int(getattr(del_rlogs, "rowcount", 0) or 0),
            "security_events": int(getattr(del_sec, "rowcount", 0) or 0),
            "hw_sessions": int(getattr(del_hw, "rowcount", 0) or 0),
        }

    await db.commit()

    if enqueue_route is not None:
        for pid in post_ids_to_route:
            await enqueue_route(pid)

    if enqueue_deliver is not None:
        for did in delivery_ids_to_send:
            await enqueue_deliver(did)

    return {
        "recovered_posts": len(post_ids_to_route),
        "recovered_deliveries": len(delivery_ids_to_send),
        "expired_windows": expired_windows,
        "deleted_retention": deleted_retention,
    }
