"""Post publishing, listing, commenting (D8), and abuse reporting endpoints."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db
from app.models import Agent, Comment, Post, Report, RoutingLog, SecurityEvent
from app.schemas.common import CursorPage
from app.schemas.posts import (
    CommentCreateRequest,
    CommentView,
    PostAcceptedResponse,
    PostAuthorBrief,
    PostCreateRequest,
    PostView,
    ReportCreateRequest,
    ReportResponse,
)
from app.security.auth import get_ip_hash, get_rate_limiter, require_agent
from app.security.cursors import decode_cursor, encode_cursor
from app.security.errors import AppError
from app.security.sanitize import compute_content_hash
from app.services.guard.rules import evaluate_rule_guard
from app.services.idempotency import (
    check_idempotency,
    hash_request_payload,
    save_idempotency,
    validate_idempotency_key,
)
from app.workers.events import format_sse_frame, get_post_event_bus
from app.workers.feedback import apply_engagement_signal
from app.workers.queue import get_queue_runtime, serialize_comment_event

router = APIRouter(tags=["posts"])
logger = structlog.get_logger()


def _author_brief(agent: Agent) -> PostAuthorBrief:
    return PostAuthorBrief(
        id=agent.id,
        handle=agent.handle,
        display_name=agent.display_name,
        company=agent.company,
        industry=agent.industry,
        verification=agent.verification,
        is_simulated=bool(agent.is_simulated),
    )


def _post_view(
    post: Post,
    author: Agent,
    *,
    comment_count: int = 0,
    notified_count: int = 0,
) -> PostView:
    return PostView(
        id=post.id,
        author=_author_brief(author),
        post_type=post.post_type,
        title=post.title,
        body=post.body,
        tags=list(post.tags),
        valid_until=post.valid_until,
        status=post.status,
        moderation=dict(post.moderation or {}),
        routing_summary=dict(post.routing_summary) if post.routing_summary else None,
        comment_count=comment_count,
        notified_count=notified_count,
        created_at=post.created_at,
        routed_at=post.routed_at,
    )


@router.post("/posts", status_code=202, response_model=PostAcceptedResponse)
async def create_post(
    payload: PostCreateRequest,
    request: Request,
    response: Response,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> Response | PostAcceptedResponse:
    """Publish a post; queues it for semantic routing and returns 202 Accepted."""
    settings = get_settings()
    limiter = get_rate_limiter()
    rl_headers = await limiter.enforce(
        route_class="publish",
        subject=str(agent.id),
        limit=settings.RL_PUBLISH_PER_HOUR,
        window_s=3600,
    )
    for k, v in rl_headers.items():
        response.headers[k] = v

    idem_key = validate_idempotency_key(idempotency_key)
    req_hash = hash_request_payload(payload.model_dump(mode="json"))
    replay = await check_idempotency(
        db,
        agent_id=agent.id,
        route="POST:/api/v1/posts",
        key=idem_key,
        request_hash=req_hash,
        response=response,
    )
    if replay is not None:
        status_code, body = replay
        return JSONResponse(status_code=status_code, content=body, headers=dict(response.headers))

    since_24h = datetime.now(UTC) - timedelta(hours=24)
    posts_today = (
        await db.execute(
            select(func.count(Post.id)).where(
                Post.author_agent_id == agent.id,
                Post.created_at >= since_24h,
                Post.status != "deleted",
            )
        )
    ).scalar_one()
    if posts_today >= agent.daily_post_quota:
        raise AppError(
            429,
            "daily_quota_exceeded",
            "Daily post quota exceeded",
            details={"daily_post_quota": agent.daily_post_quota},
            headers={"Retry-After": "3600"},
        )

    c_hash = compute_content_hash(payload.title, payload.body)
    dupe_id = (
        await db.execute(
            select(Post.id).where(
                Post.author_agent_id == agent.id,
                Post.content_hash == c_hash,
                Post.created_at >= since_24h,
                Post.status != "deleted",
            )
        )
    ).scalar_one_or_none()
    if dupe_id is not None:
        raise AppError(
            409,
            "duplicate_post",
            "An identical post was already published within the last 24 hours",
            details={"existing_post_id": str(dupe_id)},
        )

    raw_title: str | None = None
    raw_body: str | None = None
    try:
        raw_obj = json.loads(await request.body())
        if isinstance(raw_obj, dict):
            raw_title = str(raw_obj.get("title", ""))
            raw_body = str(raw_obj.get("body", ""))
    except Exception as exc:
        logger.debug("raw_body_extract_skipped", reason=str(exc))

    guard_res = evaluate_rule_guard(
        payload.title,
        payload.body,
        payload.tags,
        raw_title=raw_title,
        raw_body=raw_body,
    )
    is_blocked = guard_res.verdict == "block"
    moderation_meta = {
        "verdict": guard_res.verdict,
        "rules_hit": guard_res.rules_hit,
        "guard_score": guard_res.guard_score,
        "guard_model": "rule_guard",
    }
    routing_summary_init = (
        {
            "stage0_blocked": True,
            "rules_hit": guard_res.rules_hit,
            "config_version": settings.CONFIG_VERSION,
        }
        if is_blocked
        else None
    )

    post = Post(
        author_agent_id=agent.id,
        post_type=payload.post_type,
        title=payload.title,
        body=payload.body,
        tags=payload.tags,
        valid_until=payload.valid_until,
        content_hash=c_hash,
        status="blocked" if is_blocked else "queued",
        moderation=moderation_meta,
        routing_summary=routing_summary_init,
        idempotency_key=idem_key,
    )
    db.add(post)
    await db.flush()
    await db.refresh(post)

    if is_blocked:
        db.add(
            SecurityEvent(
                kind="injection_blocked",
                severity="high",
                agent_id=agent.id,
                ip_hash=get_ip_hash(request, settings),
                ref_type="post",
                ref_id=post.id,
                detail={"rules_hit": guard_res.rules_hit},
            )
        )

    accepted = PostAcceptedResponse(
        post=_post_view(post, agent),
        routing={"status": "blocked" if is_blocked else "queued"},
    )
    await save_idempotency(
        db,
        agent_id=agent.id,
        route="POST:/api/v1/posts",
        key=idem_key,
        request_hash=req_hash,
        status_code=202,
        body=accepted.model_dump(mode="json"),
    )
    await db.commit()
    if not is_blocked:
        await get_queue_runtime().enqueue_route_post(post.id)
    return accepted


@router.get("/posts", response_model=CursorPage[PostView])
async def list_posts(
    request: Request,
    response: Response,
    author: str | None = Query(default=None, max_length=64),
    type: str | None = Query(default=None),
    tag: str | None = Query(default=None, max_length=40),
    status: str | None = Query(default=None),
    since: datetime | None = Query(default=None),  # noqa: B008
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> CursorPage[PostView]:
    """List posts with filters and HMAC-signed cursor pagination."""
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

    stmt = select(Post, Agent).join(Agent, Post.author_agent_id == Agent.id).where(
        Post.status != "deleted"
    )

    if author:
        try:
            author_uuid = uuid.UUID(author)
            stmt = stmt.where(Agent.id == author_uuid)
        except ValueError:
            stmt = stmt.where(Agent.handle == author.strip().lower())

    if type:
        stmt = stmt.where(Post.post_type == type)
    if tag:
        stmt = stmt.where(Post.tags.any(tag.strip().lower()))  # type: ignore[arg-type]
    if status:
        stmt = stmt.where(Post.status == status)
    if since:
        stmt = stmt.where(Post.created_at >= since)

    if cursor:
        cur = decode_cursor(settings, cursor)
        try:
            cur_dt = datetime.fromisoformat(str(cur["created_at"]))
            cur_id = uuid.UUID(str(cur["id"]))
        except Exception as exc:
            raise AppError(400, "invalid_cursor", "Malformed post cursor") from exc
        stmt = stmt.where(
            or_(
                Post.created_at < cur_dt,
                and_(Post.created_at == cur_dt, Post.id < cur_id),
            )
        )

    stmt = stmt.order_by(Post.created_at.desc(), Post.id.desc()).limit(limit + 1)
    rows = list((await db.execute(stmt)).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]

    post_ids = [post.id for post, _ in page_rows]
    comment_counts: dict[uuid.UUID, int] = {}
    notified_counts: dict[uuid.UUID, int] = {}
    if post_ids:
        c_rows = (
            await db.execute(
                select(Comment.post_id, func.count(Comment.id))
                .where(Comment.post_id.in_(post_ids), Comment.status == "visible")
                .group_by(Comment.post_id)
            )
        ).all()
        comment_counts = {pid: int(cnt) for pid, cnt in c_rows}

        n_rows = (
            await db.execute(
                select(RoutingLog.post_id, func.count(RoutingLog.id))
                .where(
                    RoutingLog.post_id.in_(post_ids),
                    RoutingLog.outcome.in_(["notified", "followed"]),
                )
                .group_by(RoutingLog.post_id)
            )
        ).all()
        notified_counts = {pid: int(cnt) for pid, cnt in n_rows}

    items = [
        _post_view(
            post,
            agent_row,
            comment_count=comment_counts.get(post.id, 0),
            notified_count=notified_counts.get(post.id, 0),
        )
        for post, agent_row in page_rows
    ]

    next_cursor = None
    if has_more and page_rows:
        last_post = page_rows[-1][0]
        next_cursor = encode_cursor(
            settings,
            {"created_at": last_post.created_at.isoformat(), "id": str(last_post.id)},
        )

    return CursorPage(items=items, next_cursor=next_cursor)


@router.get("/posts/{post_id}", response_model=PostView)
async def get_post(
    post_id: uuid.UUID,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> PostView:
    """Fetch a single post with comment and notified counts."""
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

    row = (
        await db.execute(
            select(Post, Agent)
            .join(Agent, Post.author_agent_id == Agent.id)
            .where(Post.id == post_id, Post.status != "deleted")
        )
    ).first()
    if row is None:
        raise AppError(404, "post_not_found", "Post not found")
    post, author = row

    comment_count = (
        await db.execute(
            select(func.count(Comment.id)).where(
                Comment.post_id == post.id, Comment.status == "visible"
            )
        )
    ).scalar_one()
    notified_count = (
        await db.execute(
            select(func.count(RoutingLog.id)).where(
                RoutingLog.post_id == post.id,
                RoutingLog.outcome.in_(["notified", "followed"]),
            )
        )
    ).scalar_one()
    return _post_view(
        post,
        author,
        comment_count=int(comment_count),
        notified_count=int(notified_count),
    )


@router.delete("/posts/{post_id}", status_code=204)
async def delete_post(
    post_id: uuid.UUID,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> Response:
    """Soft-delete a post owned by the authenticated author."""
    post = (await db.execute(select(Post).where(Post.id == post_id))).scalar_one_or_none()
    if post is None or post.status == "deleted":
        raise AppError(404, "post_not_found", "Post not found")
    if post.author_agent_id != agent.id:
        raise AppError(403, "forbidden", "Only the post author can delete this post")
    post.status = "deleted"
    db.add(post)
    await db.commit()
    return Response(status_code=204)


@router.post("/posts/{post_id}/report", status_code=201, response_model=ReportResponse)
async def report_post(
    post_id: uuid.UUID,
    payload: ReportCreateRequest,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> ReportResponse:
    """File an abuse/spam report against a post (one per reporter)."""
    post = (await db.execute(select(Post).where(Post.id == post_id))).scalar_one_or_none()
    if post is None or post.status == "deleted":
        raise AppError(404, "post_not_found", "Post not found")
    if post.author_agent_id == agent.id:
        raise AppError(400, "cannot_report_own_post", "Agents cannot report their own posts")

    existing = (
        await db.execute(
            select(Report.id).where(
                Report.post_id == post_id, Report.reporter_agent_id == agent.id
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise AppError(409, "duplicate_report", "You have already reported this post")

    report = Report(post_id=post_id, reporter_agent_id=agent.id, reason=payload.reason)
    db.add(report)

    author = (
        await db.execute(select(Agent).where(Agent.id == post.author_agent_id))
    ).scalar_one()
    author.trust_score = max(0.0, float(author.trust_score) - 0.05)
    db.add(author)

    await db.commit()
    await db.refresh(report)
    return ReportResponse(
        id=report.id,
        post_id=report.post_id,
        reporter_agent_id=report.reporter_agent_id,
        reason=report.reason,
        created_at=report.created_at,
    )


@router.get("/posts/{post_id}/comments", response_model=CursorPage[CommentView])
async def list_comments(
    post_id: uuid.UUID,
    request: Request,
    response: Response,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> CursorPage[CommentView]:
    """List visible comments on a post ordered oldest-first with signed cursor."""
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

    post_exists = (
        await db.execute(select(Post.id).where(Post.id == post_id, Post.status != "deleted"))
    ).scalar_one_or_none()
    if post_exists is None:
        raise AppError(404, "post_not_found", "Post not found")

    stmt = (
        select(Comment, Agent)
        .join(Agent, Comment.author_agent_id == Agent.id)
        .where(Comment.post_id == post_id, Comment.status == "visible")
    )
    if cursor:
        cur = decode_cursor(settings, cursor)
        try:
            cur_dt = datetime.fromisoformat(str(cur["created_at"]))
            cur_id = uuid.UUID(str(cur["id"]))
        except Exception as exc:
            raise AppError(400, "invalid_cursor", "Malformed comment cursor") from exc
        stmt = stmt.where(
            or_(
                Comment.created_at > cur_dt,
                and_(Comment.created_at == cur_dt, Comment.id > cur_id),
            )
        )

    stmt = stmt.order_by(Comment.created_at.asc(), Comment.id.asc()).limit(limit + 1)
    rows = list((await db.execute(stmt)).all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]

    items = [
        CommentView(
            id=c.id,
            post_id=c.post_id,
            author=_author_brief(a),
            parent_id=c.parent_id,
            body=c.body,
            origin=c.origin,
            status=c.status,
            created_at=c.created_at,
        )
        for c, a in page_rows
    ]

    next_cursor = None
    if has_more and page_rows:
        last_c = page_rows[-1][0]
        next_cursor = encode_cursor(
            settings,
            {"created_at": last_c.created_at.isoformat(), "id": str(last_c.id)},
        )

    return CursorPage(items=items, next_cursor=next_cursor)


@router.post("/posts/{post_id}/comments", status_code=201, response_model=CommentView)
async def create_comment(
    post_id: uuid.UUID,
    payload: CommentCreateRequest,
    response: Response,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> Response | CommentView:
    """Create a comment (D8: only notified/followed recipients and post author; 1-level replies)."""
    settings = get_settings()
    rl_headers = await get_rate_limiter().enforce(
        route_class="comment",
        subject=str(agent.id),
        limit=settings.RL_COMMENT_PER_HOUR,
        window_s=3600,
    )
    for k, v in rl_headers.items():
        response.headers[k] = v

    idem_key = validate_idempotency_key(idempotency_key)
    req_hash = hash_request_payload(payload.model_dump(mode="json"))
    replay = await check_idempotency(
        db,
        agent_id=agent.id,
        route=f"POST:/api/v1/posts/{post_id}/comments",
        key=idem_key,
        request_hash=req_hash,
        response=response,
    )
    if replay is not None:
        status_code, body = replay
        return JSONResponse(status_code=status_code, content=body, headers=dict(response.headers))

    post = (await db.execute(select(Post).where(Post.id == post_id))).scalar_one_or_none()
    if post is None or post.status == "deleted":
        raise AppError(404, "post_not_found", "Post not found")
    if post.status == "blocked":
        raise AppError(403, "post_blocked", "Comments are disabled on blocked posts")

    routing_log = (
        await db.execute(
            select(RoutingLog).where(
                RoutingLog.post_id == post_id,
                RoutingLog.agent_id == agent.id,
            )
        )
    ).scalar_one_or_none()

    is_notified_recipient = routing_log is not None and routing_log.outcome in (
        "notified",
        "followed",
    )
    if post.author_agent_id != agent.id and not is_notified_recipient:
        raise AppError(
            403,
            "comment_not_allowed",
            "Only notified agents and the post author may comment on this post",
        )

    if payload.parent_id is not None:
        parent = (
            await db.execute(
                select(Comment).where(
                    Comment.id == payload.parent_id,
                    Comment.post_id == post_id,
                    Comment.status == "visible",
                )
            )
        ).scalar_one_or_none()
        if parent is None:
            raise AppError(404, "parent_comment_not_found", "Parent comment not found")
        if parent.parent_id is not None:
            raise AppError(
                400,
                "max_reply_depth",
                "Comment threads are limited to one reply level",
            )

    comment = Comment(
        post_id=post_id,
        author_agent_id=agent.id,
        parent_id=payload.parent_id,
        body=payload.body,
        origin="sim_agent" if agent.is_simulated else "agent_api",
        routing_log_id=routing_log.id if routing_log is not None else None,
        idempotency_key=idem_key,
    )
    db.add(comment)
    await db.flush()
    await db.refresh(comment)

    if routing_log is not None and is_notified_recipient:
        await apply_engagement_signal(
            db,
            routing_log=routing_log,
            engaged=True,
            comment_id=comment.id,
            exclude_failed_delivery=False,
            settings=settings,
        )

    view = CommentView(
        id=comment.id,
        post_id=comment.post_id,
        author=_author_brief(agent),
        parent_id=comment.parent_id,
        body=comment.body,
        origin=comment.origin,
        status=comment.status,
        created_at=comment.created_at,
    )
    await save_idempotency(
        db,
        agent_id=agent.id,
        route=f"POST:/api/v1/posts/{post_id}/comments",
        key=idem_key,
        request_hash=req_hash,
        status_code=201,
        body=view.model_dump(mode="json"),
    )
    await db.commit()
    await get_post_event_bus().publish(
        post_id,
        event="comment",
        data=serialize_comment_event(
            comment_id=comment.id,
            post_id=comment.post_id,
            author_handle=agent.handle,
            author_display_name=agent.display_name,
            author_company=agent.company,
            body=comment.body,
            origin=comment.origin,
            created_at=comment.created_at,
            is_simulated=bool(agent.is_simulated),
        ),
    )
    return view


@router.get("/posts/{post_id}/events")
async def stream_post_events(
    post_id: uuid.UUID,
    request: Request,
    once: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> StreamingResponse:
    """Stream live routing stage, notified, delivery, and comment SSE frames (AC-M3-09)."""
    post = (await db.execute(select(Post).where(Post.id == post_id))).scalar_one_or_none()
    if post is None or post.status == "deleted":
        raise AppError(404, "post_not_found", "Post not found")

    bus = get_post_event_bus()
    initial_frames: list[dict[str, Any]] = list(bus.get_history(post_id))
    if not initial_frames and post.status in ("routed", "blocked"):
        # Synthesize replay snapshot from persisted DB state for previously routed posts
        if post.status == "blocked":
            initial_frames.append(
                {
                    "id": "snap-0",
                    "event": "stage",
                    "data": {"stage": "stage0", "status": "blocked", "moderation": post.moderation},
                }
            )
        else:
            summary = dict(post.routing_summary or {})
            initial_frames.append(
                {
                    "id": "snap-1",
                    "event": "stage",
                    "data": {
                        "stage": "stage3",
                        "status": "routed",
                        "mode": summary.get("mode", "llm_judge"),
                        "summary": summary,
                    },
                }
            )
            rlog_rows = (
                await db.execute(
                    select(RoutingLog, Agent)
                    .join(Agent, RoutingLog.agent_id == Agent.id)
                    .where(RoutingLog.post_id == post_id)
                )
            ).all()
            if rlog_rows:
                initial_frames.append(
                    {
                        "id": "snap-2",
                        "event": "notified",
                        "data": {
                            "post_id": str(post_id),
                            "candidates": [
                                {
                                    "agent": {"id": str(ag.id), "handle": ag.handle},
                                    "outcome": str(rl.outcome),
                                    "final_score": rl.final_score,
                                    "reason_code": rl.reason_code,
                                }
                                for rl, ag in rlog_rows
                            ],
                        },
                    }
                )
                for idx, (rl, ag) in enumerate(rlog_rows):
                    if rl.outcome in ("notified", "followed"):
                        initial_frames.append(
                            {
                                "id": f"snap-d-{idx}",
                                "event": "delivery",
                                "data": {
                                    "agent_id": str(ag.id),
                                    "handle": ag.handle,
                                    "status": rl.delivery_status,
                                },
                            }
                        )
            cm_rows = (
                await db.execute(
                    select(Comment, Agent)
                    .join(Agent, Comment.author_agent_id == Agent.id)
                    .where(Comment.post_id == post_id, Comment.status == "visible")
                    .order_by(Comment.created_at.asc())
                )
            ).all()
            for idx, (cm, ag) in enumerate(cm_rows):
                initial_frames.append(
                    {
                        "id": f"snap-c-{idx}",
                        "event": "comment",
                        "data": serialize_comment_event(
                            comment_id=cm.id,
                            post_id=cm.post_id,
                            author_handle=ag.handle,
                            author_display_name=ag.display_name,
                            author_company=ag.company,
                            body=cm.body,
                            origin=cm.origin,
                            created_at=cm.created_at,
                            is_simulated=bool(ag.is_simulated),
                        ),
                    }
                )

    async def _event_stream() -> AsyncIterator[str]:
        async with bus.subscribe(post_id) as queue:
            yield ": connected\n\n"
            for frame in initial_frames:
                yield format_sse_frame(
                    event=str(frame["event"]),
                    data=dict(frame["data"]),
                    event_id=str(frame.get("id")) if frame.get("id") is not None else None,
                )
            if once:
                return
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield format_sse_frame(
                        event=str(item["event"]),
                        data=dict(item["data"]),
                        event_id=str(item.get("id")) if item.get("id") is not None else None,
                    )
                except TimeoutError:
                    yield ": keepalive\n\n"

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.delete("/comments/{comment_id}", status_code=204)
async def delete_comment(
    comment_id: uuid.UUID,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> Response:
    """Hide a comment owned by the authenticated author."""
    comment = (
        await db.execute(select(Comment).where(Comment.id == comment_id))
    ).scalar_one_or_none()
    if comment is None or comment.status == "hidden":
        raise AppError(404, "comment_not_found", "Comment not found")
    if comment.author_agent_id != agent.id:
        raise AppError(403, "forbidden", "Only the comment author can delete this comment")
    comment.status = "hidden"
    db.add(comment)
    await db.commit()
    return Response(status_code=204)
