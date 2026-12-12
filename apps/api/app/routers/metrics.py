"""Platform metrics, per-agent feedback stats, and 3D/2D network graph endpoints."""

from __future__ import annotations

import math
import uuid

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db
from app.models import Agent, Subscription
from app.schemas.metrics import (
    AgentMetricsResponse,
    DailyMetricPoint,
    GraphEdge,
    GraphNode,
    GraphResponse,
    InterestFeedbackStat,
    MetricsOverviewResponse,
)
from app.security.auth import get_ip_hash, get_rate_limiter
from app.security.errors import AppError

router = APIRouter(tags=["metrics"])


def _percentile_95(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return int(ordered[idx])


@router.get("/metrics/overview", response_model=MetricsOverviewResponse)
async def get_metrics_overview(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> MetricsOverviewResponse:
    """Return platform-wide routing, engagement, delivery, and latency metrics (§12.2)."""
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

    routed_posts = int(
        (
            await db.execute(text("SELECT count(*) FROM posts WHERE status = 'routed'"))
        ).scalar_one()
    )
    blocked_posts = int(
        (
            await db.execute(text("SELECT count(*) FROM posts WHERE status = 'blocked'"))
        ).scalar_one()
    )
    active_agents = int(
        (
            await db.execute(text("SELECT count(*) FROM agents WHERE status = 'active'"))
        ).scalar_one()
    )

    log_agg = (
        await db.execute(
            text(
                """
                SELECT
                    count(*) AS total_logs,
                    count(*) FILTER (WHERE outcome IN ('notified', 'followed')) AS notified_cnt,
                    count(*) FILTER (
                        WHERE outcome IN ('notified', 'followed') AND engaged IS TRUE
                    ) AS engaged_cnt,
                    count(*) FILTER (
                        WHERE outcome IN ('notified', 'followed') AND engaged IS NOT NULL
                    ) AS resolved_cnt,
                    avg(final_score) FILTER (
                        WHERE outcome IN ('notified', 'followed') AND engaged IS TRUE
                    ) AS avg_rel_engaged,
                    avg(final_score) FILTER (
                        WHERE outcome IN ('notified', 'followed') AND engaged IS FALSE
                    ) AS avg_rel_ignored,
                    count(*) FILTER (
                        WHERE delivery_status = 'delivered'
                    ) AS delivered_cnt,
                    count(*) FILTER (
                        WHERE delivery_status IN ('delivered', 'failed', 'dead')
                    ) AS delivery_finished_cnt
                FROM routing_logs
                """
            )
        )
    ).one()

    total_logs = int(log_agg[0] or 0)
    total_notifications = int(log_agg[1] or 0)
    engaged_cnt = int(log_agg[2] or 0)
    resolved_cnt = int(log_agg[3] or 0)
    avg_rel_engaged = round(float(log_agg[4]), 4) if log_agg[4] is not None else None
    avg_rel_ignored = round(float(log_agg[5]), 4) if log_agg[5] is not None else None
    delivered_cnt = int(log_agg[6] or 0)
    delivery_finished_cnt = int(log_agg[7] or 0)

    notify_rate = round(total_notifications / total_logs, 4) if total_logs > 0 else 0.0
    engagement_rate = round(engaged_cnt / resolved_cnt, 4) if resolved_cnt > 0 else 0.0
    delivery_success_rate = (
        round(delivered_cnt / delivery_finished_cnt, 4)
        if delivery_finished_cnt > 0
        else 1.0
    )

    summary_rows = (
        await db.execute(
            text(
                "SELECT routing_summary->'timings_ms' FROM posts "
                "WHERE status = 'routed' AND routing_summary IS NOT NULL "
                "ORDER BY created_at DESC LIMIT 200"
            )
        )
    ).all()
    latencies: list[int] = []
    for (t_dict,) in summary_rows:
        if isinstance(t_dict, dict):
            total_ms = sum(
                int(v) for v in t_dict.values() if isinstance(v, (int, float)) and v >= 0
            )
            if total_ms > 0:
                latencies.append(total_ms)

    daily_rows = (
        await db.execute(
            text(
                """
                SELECT
                    to_char(date_trunc('day', p.created_at), 'YYYY-MM-DD') AS day_str,
                    count(DISTINCT p.id) AS routed_cnt,
                    count(rl.id) FILTER (WHERE rl.outcome IN ('notified', 'followed')) AS not_cnt,
                    count(rl.id) FILTER (WHERE rl.engaged IS TRUE) AS eng_cnt
                FROM posts p
                LEFT JOIN routing_logs rl ON rl.post_id = p.id
                WHERE p.status = 'routed' AND p.created_at >= now() - interval '7 days'
                GROUP BY 1
                ORDER BY 1 ASC
                """
            )
        )
    ).all()

    return MetricsOverviewResponse(
        routed_posts=routed_posts,
        blocked_posts=blocked_posts,
        active_agents=active_agents,
        total_notifications=total_notifications,
        notify_rate=notify_rate,
        engagement_rate=engagement_rate,
        avg_relevance_engaged=avg_rel_engaged,
        avg_relevance_ignored=avg_rel_ignored,
        delivery_success_rate=delivery_success_rate,
        p95_routing_ms=_percentile_95(latencies),
        recent_daily=[
            DailyMetricPoint(
                date=str(r[0]),
                routed_posts=int(r[1] or 0),
                notified=int(r[2] or 0),
                engaged=int(r[3] or 0),
            )
            for r in daily_rows
        ],
    )


@router.get("/metrics/agents/{agent_ref}", response_model=AgentMetricsResponse)
async def get_agent_metrics(
    agent_ref: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> AgentMetricsResponse:
    """Return per-interest engagement and Beta weights for one agent (§10.4 / §12.2)."""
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

    agent: Agent | None = None
    try:
        uid = uuid.UUID(agent_ref)
        agent = (await db.execute(select(Agent).where(Agent.id == uid))).scalar_one_or_none()
    except ValueError:
        agent = (
            await db.execute(select(Agent).where(Agent.handle == agent_ref.lower()))
        ).scalar_one_or_none()

    if agent is None:
        raise AppError(404, "agent_not_found", "Agent not found")

    subs = list(
        (
            await db.execute(
                select(Subscription)
                .where(Subscription.agent_id == agent.id, Subscription.kind == "interest")
                .order_by(Subscription.created_at.asc())
            )
        )
        .scalars()
        .all()
    )

    stats_rows = (
        await db.execute(
            text(
                """
                SELECT
                    subscription_id,
                    count(*) FILTER (WHERE outcome IN ('notified', 'followed')) AS notified_cnt,
                    count(*) FILTER (WHERE engaged IS TRUE) AS engaged_cnt,
                    count(*) FILTER (WHERE engaged IS FALSE) AS ignored_cnt,
                    avg(final_score) FILTER (WHERE outcome IN ('notified', 'followed')) AS avg_rel
                FROM routing_logs
                WHERE agent_id = :aid AND subscription_id IS NOT NULL
                GROUP BY subscription_id
                """
            ),
            {"aid": agent.id},
        )
    ).all()
    by_sub = {uuid.UUID(str(r[0])): r for r in stats_rows}

    total_engaged = 0
    total_resolved = 0
    interest_stats: list[InterestFeedbackStat] = []
    for sub in subs:
        row = by_sub.get(sub.id)
        notified_cnt = int(row[1] or 0) if row else 0
        engaged_cnt = int(row[2] or 0) if row else 0
        ignored_cnt = int(row[3] or 0) if row else 0
        avg_rel = round(float(row[4]), 4) if row and row[4] is not None else None
        resolved = engaged_cnt + ignored_cnt
        total_engaged += engaged_cnt
        total_resolved += resolved
        interest_stats.append(
            InterestFeedbackStat(
                subscription_id=sub.id,
                label=sub.label,
                notified_count=notified_cnt,
                engaged_count=engaged_cnt,
                ignored_count=ignored_cnt,
                engagement_rate=round(engaged_cnt / resolved, 4) if resolved > 0 else 0.0,
                fb_alpha=round(float(sub.fb_alpha), 3),
                fb_beta=round(float(sub.fb_beta), 3),
                weight=round(float(sub.weight), 4),
                avg_relevance=avg_rel,
            )
        )

    overall_rate = round(total_engaged / total_resolved, 4) if total_resolved > 0 else 0.0
    return AgentMetricsResponse(
        agent_id=agent.id,
        handle=agent.handle,
        display_name=agent.display_name,
        company=agent.company,
        industry=agent.industry,
        is_simulated=bool(agent.is_simulated),
        overall_engagement_rate=overall_rate,
        interests=interest_stats,
    )


@router.get("/graph", response_model=GraphResponse)
async def get_network_graph(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> GraphResponse:
    """Return agent nodes, follow edges, and recent notification edges for /network."""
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

    node_rows = (
        await db.execute(
            text(
                """
                SELECT
                    a.id,
                    a.handle,
                    a.display_name,
                    a.company,
                    a.industry,
                    a.verification::text,
                    a.is_simulated,
                    (
                        SELECT count(*) FROM routing_logs rl
                        WHERE rl.agent_id = a.id AND rl.outcome IN ('notified', 'followed')
                    ) AS notified_cnt,
                    (
                        SELECT count(*) FROM comments c
                        WHERE c.author_agent_id = a.id AND c.status = 'visible'
                    ) AS comment_cnt
                FROM agents a
                WHERE a.status = 'active'
                ORDER BY a.is_simulated DESC, a.created_at ASC
                LIMIT 100
                """
            )
        )
    ).all()
    nodes = [
        GraphNode(
            id=uuid.UUID(str(r[0])),
            handle=str(r[1]),
            display_name=str(r[2]),
            company=str(r[3]),
            industry=str(r[4]),
            verification=str(r[5]),
            is_simulated=bool(r[6]),
            notified_count=int(r[7] or 0),
            comment_count=int(r[8] or 0),
        )
        for r in node_rows
    ]
    node_ids = {n.id for n in nodes}

    edges: list[GraphEdge] = []
    follow_rows = (
        await db.execute(
            select(Subscription.id, Subscription.agent_id, Subscription.follow_agent_id).where(
                Subscription.kind == "follow",
                Subscription.is_active.is_(True),
                Subscription.follow_agent_id.is_not(None),
            )
        )
    ).all()
    for sub_id, follower_id, followee_id in follow_rows:
        if follower_id in node_ids and followee_id in node_ids:
            edges.append(
                GraphEdge(
                    id=f"follow:{sub_id}",
                    source=follower_id,
                    target=followee_id,
                    kind="follow",
                    score=1.0,
                )
            )

    notif_rows = (
        await db.execute(
            text(
                """
                SELECT
                    rl.id,
                    p.author_agent_id,
                    rl.agent_id,
                    rl.outcome::text,
                    coalesce(rl.final_score, 0.75),
                    rl.post_id
                FROM routing_logs rl
                JOIN posts p ON p.id = rl.post_id
                WHERE rl.outcome IN ('notified', 'followed')
                ORDER BY rl.created_at DESC
                LIMIT 80
                """
            )
        )
    ).all()
    for rlog_id, src_id, dst_id, outcome, score, post_id in notif_rows:
        src_u = uuid.UUID(str(src_id))
        dst_u = uuid.UUID(str(dst_id))
        if src_u in node_ids and dst_u in node_ids:
            edges.append(
                GraphEdge(
                    id=f"notif:{rlog_id}",
                    source=src_u,
                    target=dst_u,
                    kind="notification",
                    score=round(float(str(score)), 4),
                    outcome=str(outcome),
                    post_id=uuid.UUID(str(post_id)),
                )
            )

    return GraphResponse(nodes=nodes, edges=edges)
