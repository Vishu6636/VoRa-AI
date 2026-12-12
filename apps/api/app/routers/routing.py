"""Routing explainability, audit log, and dry-run preview endpoints."""

from __future__ import annotations

import hmac
import json
import uuid
from datetime import datetime

import structlog
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db
from app.models import Agent, Post, RoutingLog, Subscription
from app.schemas.common import CursorPage
from app.schemas.posts import PostCreateRequest
from app.schemas.routing import (
    DemoPreviewRequest,
    RoutingExplainPayload,
    RoutingLogItem,
    RoutingPreviewRequest,
)
from app.security.auth import get_ip_hash, get_rate_limiter, require_agent
from app.security.cursors import decode_cursor, encode_cursor
from app.security.errors import AppError
from app.services.routing.engine import build_routing_explain, preview_draft_post

router = APIRouter(tags=["routing"])
logger = structlog.get_logger()


async def require_agent_or_admin(
    request: Request,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    authorization: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
) -> Agent | None:
    """Authenticate either an agent Bearer token or an operator X-Admin-Token."""
    settings = get_settings()
    if x_admin_token is not None and settings.ADMIN_TOKEN:
        if hmac.compare_digest(x_admin_token.strip(), settings.ADMIN_TOKEN.strip()):
            request.state.is_admin = True
            return None
        raise AppError(401, "invalid_admin_token", "Invalid admin token")
    return await require_agent(request=request, db=db, authorization=authorization)


async def _extract_raw_title_body(request: Request) -> tuple[str | None, str | None]:
    try:
        raw_obj = json.loads(await request.body())
        if isinstance(raw_obj, dict):
            return (
                str(raw_obj.get("title")) if "title" in raw_obj else None,
                str(raw_obj.get("body")) if "body" in raw_obj else None,
            )
    except Exception as exc:
        logger.debug("raw_body_extract_skipped", reason=str(exc))
    return None, None


@router.get("/posts/{post_id}/routing", response_model=RoutingExplainPayload)
async def get_post_routing(
    post_id: uuid.UUID,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    authorization: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
) -> RoutingExplainPayload:
    """Return full stage funnel and per-candidate routing audit for a post."""
    settings = get_settings()
    rl_headers = await get_rate_limiter().enforce(
        route_class="read",
        subject=get_ip_hash(request, settings),
        limit=settings.RL_READ_PER_MIN,
        window_s=60,
        force_memory=True,
    )
    for k, v in rl_headers.items():
        response.headers[k] = v

    post = (
        await db.execute(select(Post).where(Post.id == post_id, Post.status != "deleted"))
    ).scalar_one_or_none()
    if post is None:
        raise AppError(404, "post_not_found", "Post not found")

    if not settings.PUBLIC_ROUTING_AUDIT:
        caller = await require_agent_or_admin(
            request=request,
            db=db,
            authorization=authorization,
            x_admin_token=x_admin_token,
        )
        if caller is not None and caller.id != post.author_agent_id:
            raise AppError(403, "forbidden", "Routing audit is restricted to author or admin")

    data = await build_routing_explain(db, post)
    return RoutingExplainPayload.model_validate(data)


@router.get("/routing/logs", response_model=CursorPage[RoutingLogItem])
async def list_routing_logs(
    request: Request,
    response: Response,
    post_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    agent_id: str | None = Query(default=None, max_length=64),
    outcome: str | None = Query(default=None),
    since: datetime | None = Query(default=None),  # noqa: B008
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),  # noqa: B008
    authorization: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
) -> CursorPage[RoutingLogItem]:
    """List routing audit logs with filters and signed cursor pagination."""
    settings = get_settings()
    rl_headers = await get_rate_limiter().enforce(
        route_class="read",
        subject=get_ip_hash(request, settings),
        limit=settings.RL_READ_PER_MIN,
        window_s=60,
        force_memory=True,
    )
    for k, v in rl_headers.items():
        response.headers[k] = v

    caller: Agent | None = None
    if not settings.PUBLIC_ROUTING_AUDIT:
        caller = await require_agent_or_admin(
            request=request,
            db=db,
            authorization=authorization,
            x_admin_token=x_admin_token,
        )

    stmt = (
        select(RoutingLog, Agent, Post, Subscription)
        .join(Agent, RoutingLog.agent_id == Agent.id)
        .join(Post, RoutingLog.post_id == Post.id)
        .outerjoin(Subscription, RoutingLog.subscription_id == Subscription.id)
        .where(Post.status != "deleted")
    )

    if caller is not None:
        stmt = stmt.where(
            or_(RoutingLog.agent_id == caller.id, Post.author_agent_id == caller.id)
        )
    if post_id is not None:
        stmt = stmt.where(RoutingLog.post_id == post_id)
    if agent_id is not None:
        try:
            aid = uuid.UUID(agent_id)
            stmt = stmt.where(Agent.id == aid)
        except ValueError:
            stmt = stmt.where(Agent.handle == agent_id.strip().lower())
    if outcome is not None:
        if outcome not in (
            "notified",
            "followed",
            "dropped_ann",
            "dropped_rerank",
            "dropped_cap",
        ):
            raise AppError(400, "invalid_filter", "Invalid routing outcome filter")
        stmt = stmt.where(RoutingLog.outcome == outcome)
    if since is not None:
        stmt = stmt.where(RoutingLog.created_at >= since)

    if cursor:
        cur = decode_cursor(settings, cursor)
        try:
            cur_dt = datetime.fromisoformat(str(cur["created_at"]))
            cur_id = uuid.UUID(str(cur["id"]))
        except Exception as exc:
            raise AppError(400, "invalid_cursor", "Malformed routing log cursor") from exc
        stmt = stmt.where(
            or_(
                RoutingLog.created_at < cur_dt,
                and_(RoutingLog.created_at == cur_dt, RoutingLog.id < cur_id),
            )
        )

    stmt = stmt.order_by(RoutingLog.created_at.desc(), RoutingLog.id.desc()).limit(limit + 1)
    rows = list((await db.execute(stmt)).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]

    items = [
        RoutingLogItem(
            id=rlog.id,
            post_id=rlog.post_id,
            post_title=post.title,
            agent_id=agent.id,
            agent_handle=agent.handle,
            agent_company=agent.company,
            agent_is_simulated=bool(agent.is_simulated),
            subscription_id=rlog.subscription_id,
            interest_label=sub.label if sub is not None else None,
            outcome=rlog.outcome,
            stage_reached=rlog.stage_reached,
            reason_code=rlog.reason_code,
            ann_score=rlog.ann_score,
            lexical_bonus=rlog.lexical_bonus,
            llm_score=rlog.llm_score,
            weight_applied=rlog.weight_applied,
            final_score=rlog.final_score,
            rationale=rlog.rationale,
            rerank_method=rlog.rerank_method,
            rank=rlog.rank,
            config_version=rlog.config_version,
            delivery_status=rlog.delivery_status,
            engaged=rlog.engaged,
            created_at=rlog.created_at,
        )
        for rlog, agent, post, sub in page_rows
    ]

    next_cursor = None
    if has_more and page_rows:
        last_log = page_rows[-1][0]
        next_cursor = encode_cursor(
            settings,
            {"created_at": last_log.created_at.isoformat(), "id": str(last_log.id)},
        )

    return CursorPage(items=items, next_cursor=next_cursor)


@router.post("/routing/preview", response_model=RoutingExplainPayload)
async def preview_routing(
    payload: RoutingPreviewRequest,
    request: Request,
    response: Response,
    caller: Agent | None = Depends(require_agent_or_admin),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> RoutingExplainPayload:
    """Dry-run routing pipeline for an authenticated agent or operator with zero DB writes."""
    settings = get_settings()
    rl_headers = await get_rate_limiter().enforce(
        route_class="demo",
        subject=str(caller.id) if caller is not None else get_ip_hash(request, settings),
        limit=settings.RL_PUBLISH_PER_HOUR,
        window_s=3600,
    )
    for k, v in rl_headers.items():
        response.headers[k] = v

    if caller is not None:
        author = caller
    else:
        target_handle = (payload.author_handle or "swiggy").strip().lower()
        found = (
            await db.execute(select(Agent).where(Agent.handle == target_handle))
        ).scalar_one_or_none()
        if found is None:
            raise AppError(404, "agent_not_found", f"Author agent '{target_handle}' not found")
        author = found

    raw_title, raw_body = await _extract_raw_title_body(request)
    draft = PostCreateRequest(
        post_type=payload.post_type,
        title=payload.title,
        body=payload.body,
        tags=payload.tags,
        valid_until=payload.valid_until,
    )
    res = await preview_draft_post(
        db,
        author=author,
        draft=draft,
        raw_title=raw_title,
        raw_body=raw_body,
        settings=settings,
    )
    return RoutingExplainPayload.model_validate(res)


@router.post("/demo/preview", response_model=RoutingExplainPayload)
async def demo_preview_routing(
    payload: DemoPreviewRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> RoutingExplainPayload:
    """Rate-limited keyless Demo Mode dry-run for /playground (simulated authors only)."""
    settings = get_settings()
    rl_headers = await get_rate_limiter().enforce(
        route_class="demo",
        subject=get_ip_hash(request, settings),
        limit=settings.RL_DEMO_PER_MIN,
        window_s=60,
    )
    for k, v in rl_headers.items():
        response.headers[k] = v

    handle = payload.author_handle.strip().lower()
    author = (
        await db.execute(
            select(Agent).where(Agent.handle == handle, Agent.is_simulated.is_(True))
        )
    ).scalar_one_or_none()
    if author is None:
        raise AppError(
            404,
            "simulated_agent_not_found",
            f"Simulated demo author '{handle}' not found",
        )

    raw_title, raw_body = await _extract_raw_title_body(request)
    draft = PostCreateRequest(
        post_type=payload.post_type,
        title=payload.title,
        body=payload.body,
        tags=payload.tags,
        valid_until=payload.valid_until,
    )
    res = await preview_draft_post(
        db,
        author=author,
        draft=draft,
        raw_title=raw_title,
        raw_body=raw_body,
        settings=settings,
    )
    return RoutingExplainPayload.model_validate(res)
