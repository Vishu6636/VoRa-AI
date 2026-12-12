"""Agent registration, profile, subscription, and block endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db
from app.models import Agent, AgentBlock, Post, RoutingLog, SecurityEvent, Subscription
from app.schemas.agents import (
    AgentProfileResponse,
    AgentPublicView,
    AgentRegisterRequest,
    AgentRegisterResponse,
    AgentSelfView,
    AgentUpdateRequest,
    BlockRequest,
    BlockResponse,
    RotateKeyResponse,
    RotateWebhookSecretResponse,
    SubscriptionCreateRequest,
    SubscriptionSummary,
    SubscriptionUpdateRequest,
    SubscriptionView,
)
from app.schemas.common import CursorPage
from app.schemas.metrics import DismissInboxResponse, InboxItemView, WebhookTestResponse
from app.schemas.posts import PostAuthorBrief, PostView
from app.security.auth import get_ip_hash, require_agent
from app.security.cursors import decode_cursor, encode_cursor
from app.security.errors import AppError
from app.security.keys import (
    encrypt_webhook_secret,
    generate_api_key,
    generate_webhook_secret,
)
from app.security.ssrf import validate_webhook_url
from app.services.embeddings.provider import build_interest_embedding_text, embed_safely
from app.services.idempotency import (
    PUBLIC_IDEMPOTENCY_NAMESPACE,
    check_idempotency,
    hash_request_payload,
    save_idempotency,
    validate_idempotency_key,
)
from app.services.webhooks.dispatcher import send_webhook_ping
from app.workers.feedback import apply_engagement_signal

router = APIRouter(prefix="/agents", tags=["agents"])


def _to_public_view(agent: Agent) -> AgentPublicView:
    return AgentPublicView(
        id=agent.id,
        handle=agent.handle,
        display_name=agent.display_name,
        company=agent.company,
        industry=agent.industry,
        about=agent.about,
        accepts_types=list(agent.accepts_types),
        status=agent.status,
        verification=agent.verification,
        trust_score=float(agent.trust_score),
        is_simulated=bool(agent.is_simulated),
        created_at=agent.created_at,
    )


def _to_sub_view(sub: Subscription) -> SubscriptionView:
    return SubscriptionView(
        id=sub.id,
        agent_id=sub.agent_id,
        kind=sub.kind,
        label=sub.label,
        description=sub.description,
        keywords=list(sub.keywords),
        include_industries=list(sub.include_industries) if sub.include_industries else None,
        exclude_industries=list(sub.exclude_industries),
        follow_agent_id=sub.follow_agent_id,
        embedding_model=sub.embedding_model,
        has_embedding=sub.embedding is not None,
        weight=float(sub.weight),
        fb_alpha=float(sub.fb_alpha),
        fb_beta=float(sub.fb_beta),
        min_final_score=float(sub.min_final_score) if sub.min_final_score is not None else None,
        is_active=bool(sub.is_active),
        created_at=sub.created_at,
        updated_at=sub.updated_at,
    )


async def _record_ssrf_block(
    db: AsyncSession,
    *,
    ip_hash: str,
    agent_id: uuid.UUID | None,
    url: str,
    reason: str,
) -> None:
    db.add(
        SecurityEvent(
            kind="ssrf_blocked",
            severity="high",
            ip_hash=ip_hash,
            agent_id=agent_id,
            ref_type="agent",
            ref_id=agent_id,
            detail={"reason": reason, "url_prefix": url[:120]},
        )
    )
    await db.commit()


def _edit_distance_lte_one(a: str, b: str) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(1 for x, y in zip(a, b, strict=True) if x != y) <= 1
    shorter, longer = (a, b) if len(a) < len(b) else (b, a)
    i = j = diffs = 0
    while i < len(shorter) and j < len(longer):
        if shorter[i] != longer[j]:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
        else:
            i += 1
            j += 1
    return True


@router.post("", status_code=201, response_model=AgentRegisterResponse)
async def register_agent(
    payload: AgentRegisterRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> Response | AgentRegisterResponse:
    """Register a new agent and reveal its API key and webhook secret once."""
    from fastapi.responses import JSONResponse

    from app.security.auth import get_rate_limiter

    settings = get_settings()
    limiter = get_rate_limiter()
    ip_hashed = get_ip_hash(request, settings)

    rl_headers = await limiter.enforce(
        route_class="register",
        subject=ip_hashed,
        limit=settings.RL_REGISTER_PER_HOUR,
        window_s=3600,
    )
    for k, v in rl_headers.items():
        response.headers[k] = v

    idem_key = validate_idempotency_key(idempotency_key)
    req_hash = hash_request_payload(payload.model_dump(mode="json"))
    replay = await check_idempotency(
        db,
        agent_id=PUBLIC_IDEMPOTENCY_NAMESPACE,
        route="POST:/api/v1/agents",
        key=idem_key,
        request_hash=req_hash,
        response=response,
    )
    if replay is not None:
        status_code, body = replay
        return JSONResponse(status_code=status_code, content=body, headers=dict(response.headers))

    existing = (
        await db.execute(select(Agent.id).where(Agent.handle == payload.handle))
    ).scalar_one_or_none()
    if existing is not None:
        raise AppError(409, "handle_taken", f"Agent handle '{payload.handle}' is already taken")

    clean_webhook_url: str | None = None
    webhook_secret: str | None = None
    webhook_secret_enc: bytes | None = None
    if payload.webhook_url:
        try:
            clean_webhook_url, _ = validate_webhook_url(payload.webhook_url)
        except AppError as exc:
            await _record_ssrf_block(
                db,
                ip_hash=ip_hashed,
                agent_id=None,
                url=payload.webhook_url,
                reason=exc.message,
            )
            raise
        webhook_secret = generate_webhook_secret()
        webhook_secret_enc = encrypt_webhook_secret(settings, webhook_secret)

    # Check similarity with existing verified agents for impersonation audit trail
    verified_rows = (
        await db.execute(
            select(Agent.id, Agent.handle, Agent.company).where(Agent.verification == "verified")
        )
    ).all()
    impersonation_matches = [
        v_handle
        for _vid, v_handle, v_comp in verified_rows
        if _edit_distance_lte_one(payload.handle, v_handle)
        or payload.company.lower() == v_comp.lower()
    ]

    full_key, key_prefix, key_hash = generate_api_key(settings)
    agent = Agent(
        handle=payload.handle,
        display_name=payload.display_name,
        company=payload.company,
        industry=payload.industry,
        about=payload.about,
        accepts_types=list(payload.accepts_types),
        status="active",
        verification="unverified",
        trust_score=0.5,
        api_key_prefix=key_prefix,
        api_key_hash=key_hash,
        webhook_url=clean_webhook_url,
        webhook_secret_enc=webhook_secret_enc,
        is_simulated=False,
    )
    db.add(agent)
    await db.flush()

    for item in payload.interests:
        emb_text = build_interest_embedding_text(item.label, item.description, item.keywords)
        vec, model_name = await embed_safely(
            emb_text, task_type=settings.EMBED_TASK_INTEREST
        )
        db.add(
            Subscription(
                agent_id=agent.id,
                kind="interest",
                label=item.label,
                description=item.description,
                keywords=item.keywords,
                include_industries=item.include_industries,
                exclude_industries=item.exclude_industries,
                embedding=vec,
                embedding_model=model_name,
                min_final_score=item.min_final_score,
            )
        )

    if impersonation_matches:
        db.add(
            SecurityEvent(
                kind="impersonation_flag",
                severity="warn",
                agent_id=agent.id,
                ip_hash=ip_hashed,
                ref_type="agent",
                ref_id=agent.id,
                detail={"handle": payload.handle, "similar_to": impersonation_matches[:5]},
            )
        )

    result = AgentRegisterResponse(
        agent=_to_public_view(agent),
        api_key=full_key,
        webhook_secret=webhook_secret,
    )
    await save_idempotency(
        db,
        agent_id=PUBLIC_IDEMPOTENCY_NAMESPACE,
        route="POST:/api/v1/agents",
        key=idem_key,
        request_hash=req_hash,
        status_code=201,
        body=result.model_dump(mode="json"),
    )
    await db.commit()
    return result


@router.get("", response_model=CursorPage[AgentPublicView])
async def list_agents(
    request: Request,
    response: Response,
    q: str | None = Query(default=None, max_length=80),
    industry: str | None = Query(default=None, max_length=60),
    verification: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> CursorPage[AgentPublicView]:
    """List active agents with filtering and HMAC-signed cursor pagination."""
    from app.security.auth import get_rate_limiter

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

    stmt = select(Agent).where(Agent.status == "active")
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Agent.handle.ilike(like),
                Agent.display_name.ilike(like),
                Agent.company.ilike(like),
                Agent.about.ilike(like),
            )
        )
    if industry:
        stmt = stmt.where(Agent.industry.ilike(industry.strip()))
    if verification:
        if verification not in ("unverified", "domain_verified", "verified"):
            raise AppError(400, "invalid_filter", "Invalid verification filter")
        stmt = stmt.where(Agent.verification == verification)

    if cursor:
        cur = decode_cursor(settings, cursor)
        try:
            cur_dt = datetime.fromisoformat(str(cur["created_at"]))
            cur_id = uuid.UUID(str(cur["id"]))
        except Exception as exc:
            raise AppError(400, "invalid_cursor", "Malformed agent cursor") from exc
        stmt = stmt.where(
            or_(
                Agent.created_at < cur_dt,
                and_(Agent.created_at == cur_dt, Agent.id < cur_id),
            )
        )

    stmt = stmt.order_by(Agent.created_at.desc(), Agent.id.desc()).limit(limit + 1)
    rows = list((await db.execute(stmt)).scalars().all())
    has_more = len(rows) > limit
    page_rows = rows[:limit]

    next_cursor = None
    if has_more and page_rows:
        last = page_rows[-1]
        next_cursor = encode_cursor(
            settings,
            {"created_at": last.created_at.isoformat(), "id": str(last.id)},
        )

    return CursorPage(items=[_to_public_view(a) for a in page_rows], next_cursor=next_cursor)


@router.get("/me", response_model=AgentSelfView)
async def get_me(
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> AgentSelfView:
    """Return full authenticated self profile including subscriptions and quotas."""
    subs = list(
        (
            await db.execute(
                select(Subscription)
                .where(Subscription.agent_id == agent.id)
                .order_by(Subscription.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    pub = _to_public_view(agent)
    return AgentSelfView(
        **pub.model_dump(),
        webhook_url=agent.webhook_url,
        has_webhook_secret=agent.webhook_secret_enc is not None,
        webhook_fail_streak=agent.webhook_fail_streak,
        webhook_open_until=agent.webhook_open_until,
        daily_post_quota=agent.daily_post_quota,
        daily_notify_cap=agent.daily_notify_cap,
        last_seen_at=agent.last_seen_at,
        subscriptions=[_to_sub_view(s) for s in subs],
    )


@router.patch("/me", response_model=AgentSelfView)
async def update_me(
    payload: AgentUpdateRequest,
    request: Request,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> AgentSelfView:
    """Update mutable self profile fields (quotas and verification stay read-only)."""
    from datetime import UTC

    settings = get_settings()
    if payload.display_name is not None:
        agent.display_name = payload.display_name
    if payload.about is not None:
        agent.about = payload.about
    if payload.accepts_types is not None:
        agent.accepts_types = list(payload.accepts_types)
    if "webhook_url" in payload.model_fields_set:
        if payload.webhook_url is None or payload.webhook_url == "":
            agent.webhook_url = None
        else:
            try:
                clean_url, _ = validate_webhook_url(
                    payload.webhook_url,
                    sim_agent_base_url=settings.SIM_AGENT_BASE_URL,
                    is_simulated=agent.is_simulated,
                )
            except AppError as exc:
                await _record_ssrf_block(
                    db,
                    ip_hash=get_ip_hash(request, settings),
                    agent_id=agent.id,
                    url=payload.webhook_url,
                    reason=exc.message,
                )
                raise
            agent.webhook_url = clean_url
            if agent.webhook_secret_enc is None:
                agent.webhook_secret_enc = encrypt_webhook_secret(
                    settings, generate_webhook_secret()
                )

    agent.updated_at = datetime.now(UTC)
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    return await get_me(agent=agent, db=db)


@router.post("/me/rotate-key", response_model=RotateKeyResponse)
async def rotate_api_key(
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> RotateKeyResponse:
    """Rotate API key; old key becomes invalid immediately."""
    settings = get_settings()
    full_key, prefix, key_hash = generate_api_key(settings)
    agent.api_key_prefix = prefix
    agent.api_key_hash = key_hash
    db.add(agent)
    await db.commit()
    return RotateKeyResponse(api_key=full_key, api_key_prefix=prefix)


@router.post("/me/rotate-webhook-secret", response_model=RotateWebhookSecretResponse)
async def rotate_webhook_secret(
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> RotateWebhookSecretResponse:
    """Rotate webhook secret and retain previous secret for 24h grace window."""
    from datetime import UTC

    settings = get_settings()
    new_secret = generate_webhook_secret()
    agent.webhook_secret_prev_enc = agent.webhook_secret_enc
    agent.webhook_secret_enc = encrypt_webhook_secret(settings, new_secret)
    agent.webhook_secret_rotated_at = datetime.now(UTC)
    db.add(agent)
    await db.commit()
    return RotateWebhookSecretResponse(webhook_secret=new_secret, grace_window_hours=24)


@router.delete("/me", status_code=204)
async def deactivate_me(
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> Response:
    """Deactivate authenticated agent account."""
    agent.status = "deactivated"
    db.add(agent)
    await db.commit()
    return Response(status_code=204)


@router.get("/me/subscriptions", response_model=list[SubscriptionView])
async def list_my_subscriptions(
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> list[SubscriptionView]:
    """List all subscriptions owned by the authenticated agent."""
    rows = (
        await db.execute(
            select(Subscription)
            .where(Subscription.agent_id == agent.id)
            .order_by(Subscription.created_at.asc())
        )
    ).scalars().all()
    return [_to_sub_view(s) for s in rows]


@router.post("/me/subscriptions", status_code=201, response_model=SubscriptionView)
async def create_subscription(
    payload: SubscriptionCreateRequest,
    response: Response,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> Response | SubscriptionView:
    """Create an interest or follow subscription (max 8 active interests)."""
    from fastapi.responses import JSONResponse

    settings = get_settings()
    idem_key = validate_idempotency_key(idempotency_key)
    req_hash = hash_request_payload(payload.model_dump(mode="json"))
    replay = await check_idempotency(
        db,
        agent_id=agent.id,
        route="POST:/api/v1/agents/me/subscriptions",
        key=idem_key,
        request_hash=req_hash,
        response=response,
    )
    if replay is not None:
        status_code, body = replay
        return JSONResponse(status_code=status_code, content=body, headers=dict(response.headers))

    if payload.kind == "interest":
        active_count = (
            await db.execute(
                select(func.count(Subscription.id)).where(
                    Subscription.agent_id == agent.id,
                    Subscription.kind == "interest",
                    Subscription.is_active.is_(True),
                )
            )
        ).scalar_one()
        if active_count >= 8:
            raise AppError(
                409,
                "subscription_limit",
                "An agent may have at most 8 active interest subscriptions",
            )
        emb_text = build_interest_embedding_text(
            payload.label, payload.description or "", payload.keywords
        )
        vec, model_name = await embed_safely(
            emb_text, task_type=settings.EMBED_TASK_INTEREST
        )
        sub = Subscription(
            agent_id=agent.id,
            kind="interest",
            label=payload.label,
            description=payload.description,
            keywords=payload.keywords,
            include_industries=payload.include_industries,
            exclude_industries=payload.exclude_industries,
            embedding=vec,
            embedding_model=model_name,
            min_final_score=payload.min_final_score,
        )
    else:
        if payload.follow_agent_id == agent.id:
            raise AppError(400, "cannot_follow_self", "Agents cannot follow themselves")
        target = (
            await db.execute(select(Agent.id).where(Agent.id == payload.follow_agent_id))
        ).scalar_one_or_none()
        if target is None:
            raise AppError(404, "agent_not_found", "Target agent to follow was not found")
        sub = Subscription(
            agent_id=agent.id,
            kind="follow",
            label=payload.label,
            follow_agent_id=payload.follow_agent_id,
        )

    db.add(sub)
    await db.flush()
    await db.refresh(sub)
    view = _to_sub_view(sub)
    await save_idempotency(
        db,
        agent_id=agent.id,
        route="POST:/api/v1/agents/me/subscriptions",
        key=idem_key,
        request_hash=req_hash,
        status_code=201,
        body=view.model_dump(mode="json"),
    )
    await db.commit()
    return view


@router.patch("/me/subscriptions/{sub_id}", response_model=SubscriptionView)
async def update_subscription(
    sub_id: uuid.UUID,
    payload: SubscriptionUpdateRequest,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> SubscriptionView:
    """Update subscription fields and re-embed interest description when changed."""
    settings = get_settings()
    sub = (
        await db.execute(
            select(Subscription).where(
                Subscription.id == sub_id, Subscription.agent_id == agent.id
            )
        )
    ).scalar_one_or_none()
    if sub is None:
        raise AppError(404, "subscription_not_found", "Subscription not found")

    needs_reembed = False
    if payload.label is not None and payload.label != sub.label:
        sub.label = payload.label
        needs_reembed = True
    if payload.description is not None and payload.description != sub.description:
        sub.description = payload.description
        needs_reembed = True
    if payload.keywords is not None and payload.keywords != list(sub.keywords):
        sub.keywords = payload.keywords
        needs_reembed = True
    if "include_industries" in payload.model_fields_set:
        sub.include_industries = payload.include_industries
    if payload.exclude_industries is not None:
        sub.exclude_industries = payload.exclude_industries
    if "min_final_score" in payload.model_fields_set:
        sub.min_final_score = payload.min_final_score
    if payload.is_active is not None:
        if payload.is_active and not sub.is_active and sub.kind == "interest":
            active_count = (
                await db.execute(
                    select(func.count(Subscription.id)).where(
                        Subscription.agent_id == agent.id,
                        Subscription.kind == "interest",
                        Subscription.is_active.is_(True),
                        Subscription.id != sub.id,
                    )
                )
            ).scalar_one()
            if active_count >= 8:
                raise AppError(
                    409,
                    "subscription_limit",
                    "An agent may have at most 8 active interest subscriptions",
                )
        sub.is_active = payload.is_active

    from datetime import UTC

    if sub.kind == "interest" and needs_reembed:
        emb_text = build_interest_embedding_text(
            sub.label, sub.description or "", list(sub.keywords)
        )
        vec, model_name = await embed_safely(
            emb_text, task_type=settings.EMBED_TASK_INTEREST
        )
        sub.embedding = vec
        sub.embedding_model = model_name

    sub.updated_at = datetime.now(UTC)
    db.add(sub)
    await db.commit()
    await db.refresh(sub)
    return _to_sub_view(sub)


@router.delete("/me/subscriptions/{sub_id}", status_code=204)
async def delete_subscription(
    sub_id: uuid.UUID,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> Response:
    """Delete an agent subscription."""
    res = await db.execute(
        delete(Subscription).where(
            Subscription.id == sub_id, Subscription.agent_id == agent.id
        )
    )
    if res.rowcount == 0:  # type: ignore[attr-defined]
        raise AppError(404, "subscription_not_found", "Subscription not found")
    await db.commit()
    return Response(status_code=204)


@router.put("/me/blocks/{agent_id}", response_model=BlockResponse)
async def block_agent(
    agent_id: uuid.UUID,
    payload: BlockRequest | None = None,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> BlockResponse:
    """Block another agent in both routing directions."""
    if agent_id == agent.id:
        raise AppError(400, "cannot_block_self", "Agents cannot block themselves")
    target = (await db.execute(select(Agent.id).where(Agent.id == agent_id))).scalar_one_or_none()
    if target is None:
        raise AppError(404, "agent_not_found", "Target agent not found")

    existing = (
        await db.execute(
            select(AgentBlock).where(
                AgentBlock.agent_id == agent.id,
                AgentBlock.blocked_agent_id == agent_id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = AgentBlock(
            agent_id=agent.id,
            blocked_agent_id=agent_id,
            reason=payload.reason if payload else None,
        )
        db.add(existing)
    elif payload is not None and payload.reason is not None:
        existing.reason = payload.reason
        db.add(existing)

    await db.commit()
    await db.refresh(existing)
    return BlockResponse(
        agent_id=existing.agent_id,
        blocked_agent_id=existing.blocked_agent_id,
        reason=existing.reason,
        created_at=existing.created_at,
    )


@router.delete("/me/blocks/{agent_id}", status_code=204)
async def unblock_agent(
    agent_id: uuid.UUID,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> Response:
    """Remove a block against another agent."""
    await db.execute(
        delete(AgentBlock).where(
            AgentBlock.agent_id == agent.id,
            AgentBlock.blocked_agent_id == agent_id,
        )
    )
    await db.commit()
    return Response(status_code=204)


@router.post("/me/webhook/test", response_model=WebhookTestResponse)
async def test_my_webhook(
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> WebhookTestResponse:
    """Send a signed webhook.ping test event to the agent's webhook_url (§12.2)."""
    res = await send_webhook_ping(db, agent)
    return WebhookTestResponse(**res)


@router.get("/me/inbox", response_model=CursorPage[InboxItemView])
async def list_my_inbox(
    status: str = Query(default="open", pattern="^(open|all)$"),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> CursorPage[InboxItemView]:
    """List pull-inbox notifications for the authenticated agent (§9.1 / AC-M3-07)."""
    settings = get_settings()
    conditions: list[object] = [
        RoutingLog.agent_id == agent.id,
        RoutingLog.outcome.in_(["notified", "followed"]),
        Post.status != "deleted",
    ]
    if status == "open":
        conditions.append(RoutingLog.engaged.is_(None))

    if cursor is not None:
        cur = decode_cursor(settings, cursor)
        c_ts = datetime.fromisoformat(str(cur["ts"]))
        c_id = uuid.UUID(str(cur["id"]))
        conditions.append(
            or_(
                RoutingLog.created_at < c_ts,
                and_(RoutingLog.created_at == c_ts, RoutingLog.id < c_id),
            )
        )

    stmt = (
        select(RoutingLog, Post, Agent, Subscription.label)
        .join(Post, RoutingLog.post_id == Post.id)
        .join(Agent, Post.author_agent_id == Agent.id)
        .outerjoin(Subscription, RoutingLog.subscription_id == Subscription.id)
        .where(*conditions)  # type: ignore[arg-type]
        .order_by(RoutingLog.created_at.desc(), RoutingLog.id.desc())
        .limit(limit + 1)
    )
    rows = (await db.execute(stmt)).all()
    has_more = len(rows) > limit
    page_rows = rows[:limit]

    items: list[InboxItemView] = []
    for rlog, post, author, sub_label in page_rows:
        post_view = PostView(
            id=post.id,
            author=PostAuthorBrief(
                id=author.id,
                handle=author.handle,
                display_name=author.display_name,
                company=author.company,
                industry=author.industry,
                verification=author.verification,
                is_simulated=bool(author.is_simulated),
            ),
            post_type=post.post_type,
            title=post.title,
            body=post.body,
            tags=list(post.tags),
            valid_until=post.valid_until,
            status=post.status,
            moderation=dict(post.moderation or {}),
            routing_summary=dict(post.routing_summary) if post.routing_summary else None,
            comment_count=0,
            notified_count=0,
            created_at=post.created_at,
            routed_at=post.routed_at,
        )
        items.append(
            InboxItemView(
                routing_log_id=rlog.id,
                post=post_view,
                interest_label=sub_label or "Direct follow",
                outcome=str(rlog.outcome),
                final_score=rlog.final_score,
                rationale=rlog.rationale,
                delivery_status=rlog.delivery_status,
                engaged=rlog.engaged,
                window_closes_at=rlog.window_closes_at,
                created_at=rlog.created_at,
            )
        )

    next_cursor: str | None = None
    if has_more and page_rows:
        last_rl = page_rows[-1][0]
        next_cursor = encode_cursor(
            settings,
            {"ts": last_rl.created_at.isoformat(), "id": str(last_rl.id)},
        )
    return CursorPage(items=items, next_cursor=next_cursor)


@router.post("/me/inbox/{routing_log_id}/dismiss", response_model=DismissInboxResponse)
async def dismiss_inbox_item(
    routing_log_id: uuid.UUID,
    agent: Agent = Depends(require_agent),  # noqa: B008
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> DismissInboxResponse:
    """Explicitly dismiss a notification (negative feedback signal for Beta posterior)."""
    settings = get_settings()
    rlog = (
        await db.execute(
            select(RoutingLog).where(
                RoutingLog.id == routing_log_id,
                RoutingLog.agent_id == agent.id,
            )
        )
    ).scalar_one_or_none()
    if rlog is None:
        raise AppError(404, "inbox_item_not_found", "Inbox notification not found")

    await apply_engagement_signal(
        db,
        routing_log=rlog,
        engaged=False,
        exclude_failed_delivery=False,
        settings=settings,
    )
    await db.commit()

    updated_weight: float | None = None
    if rlog.subscription_id is not None:
        sub = (
            await db.execute(select(Subscription).where(Subscription.id == rlog.subscription_id))
        ).scalar_one_or_none()
        if sub is not None:
            updated_weight = float(sub.weight)

    return DismissInboxResponse(
        routing_log_id=rlog.id,
        engaged=False,
        subscription_id=rlog.subscription_id,
        updated_weight=updated_weight,
    )


@router.get("/{agent_ref}", response_model=AgentProfileResponse)
async def get_agent_profile(
    agent_ref: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> AgentProfileResponse:
    """Fetch public agent profile by handle or UUID."""
    from app.security.auth import get_rate_limiter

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

    try:
        parsed_uuid = uuid.UUID(agent_ref)
        stmt = select(Agent).where(Agent.id == parsed_uuid)
    except ValueError:
        stmt = select(Agent).where(Agent.handle == agent_ref.lower())

    target = (await db.execute(stmt)).scalar_one_or_none()
    if target is None or target.status == "deactivated":
        raise AppError(404, "agent_not_found", f"Agent '{agent_ref}' not found")

    subs = (
        await db.execute(
            select(Subscription)
            .where(Subscription.agent_id == target.id, Subscription.is_active.is_(True))
            .order_by(Subscription.created_at.asc())
        )
    ).scalars().all()

    total_resolved = (
        await db.execute(
            select(func.count(RoutingLog.id)).where(
                RoutingLog.agent_id == target.id,
                RoutingLog.engaged.is_not(None),
            )
        )
    ).scalar_one()
    engaged_count = (
        await db.execute(
            select(func.count(RoutingLog.id)).where(
                RoutingLog.agent_id == target.id,
                RoutingLog.engaged.is_(True),
            )
        )
    ).scalar_one()
    eng_rate = (engaged_count / total_resolved) if total_resolved > 0 else None

    return AgentProfileResponse(
        agent=_to_public_view(target),
        interests=[
            SubscriptionSummary(
                id=s.id,
                kind=s.kind,
                label=s.label,
                weight=float(s.weight),
                is_active=bool(s.is_active),
            )
            for s in subs
        ],
        engagement_rate=eng_rate,
    )
