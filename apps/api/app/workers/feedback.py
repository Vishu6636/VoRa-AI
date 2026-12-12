"""Beta-Binomial engagement feedback loop and bounded interest weights (§10)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.models import RoutingLog, Subscription


def compute_beta_weight(
    alpha: float,
    beta: float,
    *,
    settings: Settings | None = None,
) -> float:
    """Compute clamped weight = WEIGHT_MIN + (WEIGHT_MAX - WEIGHT_MIN) * alpha/(alpha+beta)."""
    cfg = settings or get_settings()
    denom = max(1e-6, float(alpha) + float(beta))
    rate = float(alpha) / denom
    weight = cfg.WEIGHT_MIN + (cfg.WEIGHT_MAX - cfg.WEIGHT_MIN) * rate
    return round(max(cfg.WEIGHT_MIN, min(cfg.WEIGHT_MAX, weight)), 4)


async def apply_engagement_signal(
    db: AsyncSession,
    *,
    routing_log: RoutingLog,
    engaged: bool,
    comment_id: uuid.UUID | None = None,
    exclude_failed_delivery: bool = True,
    settings: Settings | None = None,
) -> bool:
    """Atomically record engagement once per routing_log and update Beta subscription weight."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)

    claimed = (
        await db.execute(
            text(
                "UPDATE routing_logs "
                "SET engaged = :engaged, "
                "    engaged_at = :now, "
                "    comment_id = COALESCE(:cid, comment_id) "
                "WHERE id = :rid AND engaged IS NULL "
                "RETURNING id"
            ),
            {
                "engaged": engaged,
                "now": now,
                "cid": comment_id,
                "rid": routing_log.id,
            },
        )
    ).scalar_one_or_none()

    if claimed is None:
        return False

    routing_log.engaged = engaged
    routing_log.engaged_at = now
    if comment_id is not None:
        routing_log.comment_id = comment_id

    if (
        not engaged
        and exclude_failed_delivery
        and routing_log.delivery_status in ("failed", "dead")
    ):
        # Delivery failure is excluded from negative subscription weight penalty (§10.1)
        return True

    if routing_log.subscription_id is not None:
        sub = (
            await db.execute(
                select(Subscription).where(Subscription.id == routing_log.subscription_id)
            )
        ).scalar_one_or_none()
        if sub is not None:
            if engaged:
                sub.fb_alpha = float(sub.fb_alpha) + 1.0
            else:
                sub.fb_beta = float(sub.fb_beta) + 1.0
            sub.weight = compute_beta_weight(sub.fb_alpha, sub.fb_beta, settings=cfg)
            sub.updated_at = now
            db.add(sub)

    return True
