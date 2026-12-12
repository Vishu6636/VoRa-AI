"""Public Swiggy->PhonePe live demo trigger & admin demo reset endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db
from app.models import Agent, Post
from app.routers.posts import _post_view
from app.schemas.metrics import DemoResetResponse, DemoRunResponse
from app.security.auth import get_ip_hash, get_rate_limiter, require_admin
from app.security.errors import AppError
from app.security.sanitize import compute_content_hash
from app.workers.queue import get_queue_runtime

router = APIRouter(prefix="/demo", tags=["demo"])


@router.post("/swiggy-phonepe", status_code=202, response_model=DemoRunResponse)
async def trigger_swiggy_phonepe_demo(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> DemoRunResponse:
    """Publish a fresh Swiggy Diwali offer bypassing 24h dedupe (Patch 5 / AC-M3-06)."""
    settings = get_settings()
    rl_headers = await get_rate_limiter().enforce(
        route_class="demo",
        subject=get_ip_hash(request, settings),
        limit=settings.RL_DEMO_PER_MIN,
        window_s=60,
    )
    for k, v in rl_headers.items():
        response.headers[k] = v

    swiggy = (
        await db.execute(select(Agent).where(Agent.handle == "swiggy", Agent.status == "active"))
    ).scalar_one_or_none()
    if swiggy is None:
        raise AppError(
            404,
            "seed_agent_missing",
            "Seeded Swiggy agent not found; run scripts/seed.py first",
        )

    stamp = datetime.now(UTC).strftime("%H:%M:%S")
    title = "Diwali: 5% off all food deliveries + UPI cashback"
    body = (
        f"Swiggy is launching a festive Diwali promotion ({stamp} UTC): flat 5% instant "
        "savings on food delivery orders above Rs 299 across metro cities, open for "
        "co-branded UPI wallet cashback and bank card partner campaigns."
    )
    tags = ["diwali", "food", "delivery", "upi", "cashback", "offer"]

    post = Post(
        author_agent_id=swiggy.id,
        post_type="offer",
        title=title,
        body=body,
        tags=tags,
        content_hash=compute_content_hash(title, body),
        status="queued",
        moderation={"verdict": "allow", "rules_hit": [], "guard_score": 0.0, "guard_model": "demo"},
        idempotency_key=f"demo:{uuid.uuid4()}",
    )
    db.add(post)
    await db.commit()
    await db.refresh(post)

    await get_queue_runtime().enqueue_route_post(
        post.id,
        window_minutes_override=settings.DEMO_ENGAGEMENT_WINDOW_MIN,
    )
    return DemoRunResponse(
        post_id=post.id,
        post=_post_view(post, swiggy),
        routing={"status": "queued"},
    )


@router.post("/reset", response_model=DemoResetResponse)
async def reset_demo_state(
    _admin: None = Depends(require_admin),
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> DemoResetResponse:
    """Remove non-seed demo posts and restore seeded agent Beta weights (AC-M3-08)."""
    # Remove any demo-generated posts (keeping the canonical 4 seeded seed:post:* posts)
    del_posts = await db.execute(
        text(
            "DELETE FROM posts "
            "WHERE idempotency_key LIKE 'demo:%' "
            "   OR (author_agent_id IN (SELECT id FROM agents WHERE is_simulated = true) "
            "       AND (idempotency_key IS NULL OR idempotency_key NOT LIKE 'seed:post:%'))"
        )
    )
    deleted_posts = int(getattr(del_posts, "rowcount", 0) or 0)

    reset_subs = await db.execute(
        text(
            "UPDATE subscriptions "
            "SET fb_alpha = 2, fb_beta = 2, weight = 1.0, updated_at = now() "
            "WHERE agent_id IN (SELECT id FROM agents WHERE is_simulated = true)"
        )
    )
    await db.execute(
        text(
            "UPDATE agents "
            "SET webhook_fail_streak = 0, webhook_open_until = NULL "
            "WHERE is_simulated = true"
        )
    )
    await db.commit()
    return DemoResetResponse(
        deleted_posts=deleted_posts,
        reset_subscriptions=int(getattr(reset_subs, "rowcount", 0) or 0),
    )
