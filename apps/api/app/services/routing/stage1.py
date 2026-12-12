"""Stage 1 SQL metadata guardrails (G1-G8) and follow-edge resolution."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agent, Subscription


@dataclass(frozen=True)
class Stage1Result:
    """Output of Stage-1 policy and eligibility evaluation."""

    registered: int
    eligible_ids: list[uuid.UUID]
    ann_eligible_ids: list[uuid.UUID]
    follower_subs: dict[uuid.UUID, Subscription]
    agents_by_id: dict[uuid.UUID, Agent]
    drops: dict[str, int]
    expired: bool


async def run_stage1_guardrails(
    db: AsyncSession,
    *,
    author: Agent,
    post_type: str,
    valid_until: datetime | None,
) -> Stage1Result:
    """Evaluate rules G1-G8 in a single SQL query and separate direct followers."""
    now = datetime.now(UTC)

    # Check total registered agents first for accurate funnel accounting
    total_registered = int(
        (await db.execute(text("SELECT count(*) FROM agents"))).scalar_one()
    )

    # G7: Post expiration halts routing for the entire post
    if valid_until is not None and valid_until <= now:
        return Stage1Result(
            registered=total_registered,
            eligible_ids=[],
            ann_eligible_ids=[],
            follower_subs={},
            agents_by_id={},
            drops={"G7_expired": total_registered},
            expired=True,
        )

    since_24h = now - timedelta(hours=24)
    author_quarantined = (
        author.verification == "unverified" and float(author.trust_score) < 0.3
    )

    # Single SQL evaluation of rules G1-G6 + G8 across all agents
    sql = text(
        """
        WITH notify_counts AS (
            SELECT agent_id, count(*)::int AS cnt
            FROM routing_logs
            WHERE created_at >= :since_24h
              AND outcome IN ('notified', 'followed')
            GROUP BY agent_id
        ),
        active_subs AS (
            SELECT DISTINCT agent_id
            FROM subscriptions
            WHERE is_active = true
        ),
        follow_edges AS (
            SELECT DISTINCT agent_id
            FROM subscriptions
            WHERE kind = 'follow'
              AND is_active = true
              AND follow_agent_id = :author_id
        )
        SELECT
            a.id,
            CASE
                WHEN a.status <> 'active' THEN 'G1_status'
                WHEN a.id = :author_id THEN 'G2_author'
                WHEN EXISTS (
                    SELECT 1 FROM agent_blocks b
                    WHERE (b.agent_id = a.id AND b.blocked_agent_id = :author_id)
                       OR (b.agent_id = :author_id AND b.blocked_agent_id = a.id)
                ) THEN 'G3_blocked'
                WHEN NOT (:post_type = ANY(a.accepts_types::text[])) THEN 'G4_post_type'
                WHEN act.agent_id IS NULL THEN 'G5_no_sub'
                WHEN COALESCE(nc.cnt, 0) >= a.daily_notify_cap THEN 'G6_daily_cap'
                WHEN :author_quarantined AND fe.agent_id IS NULL THEN 'G8_quarantine'
                ELSE 'eligible'
            END AS stage1_outcome,
            (fe.agent_id IS NOT NULL) AS is_follower
        FROM agents a
        LEFT JOIN notify_counts nc ON nc.agent_id = a.id
        LEFT JOIN active_subs act ON act.agent_id = a.id
        LEFT JOIN follow_edges fe ON fe.agent_id = a.id
        """
    )

    rows = (
        await db.execute(
            sql,
            {
                "author_id": author.id,
                "post_type": post_type,
                "since_24h": since_24h,
                "author_quarantined": author_quarantined,
            },
        )
    ).all()

    drops: dict[str, int] = {}
    eligible_ids: list[uuid.UUID] = []
    follower_ids: list[uuid.UUID] = []

    for row in rows:
        agent_id = uuid.UUID(str(row[0]))
        outcome = str(row[1])
        is_follower = bool(row[2])
        if outcome == "eligible":
            eligible_ids.append(agent_id)
            if is_follower:
                follower_ids.append(agent_id)
        else:
            drops[outcome] = drops.get(outcome, 0) + 1

    agents_by_id: dict[uuid.UUID, Agent] = {}
    if eligible_ids:
        from sqlalchemy import select

        agent_rows = (
            await db.execute(select(Agent).where(Agent.id.in_(eligible_ids)))
        ).scalars().all()
        agents_by_id = {a.id: a for a in agent_rows}

    follower_subs: dict[uuid.UUID, Subscription] = {}
    if follower_ids:
        from sqlalchemy import select

        sub_rows = (
            await db.execute(
                select(Subscription).where(
                    Subscription.agent_id.in_(follower_ids),
                    Subscription.kind == "follow",
                    Subscription.follow_agent_id == author.id,
                    Subscription.is_active.is_(True),
                )
            )
        ).scalars().all()
        for sub in sub_rows:
            follower_subs[sub.agent_id] = sub

    ann_eligible_ids = [aid for aid in eligible_ids if aid not in follower_subs]

    return Stage1Result(
        registered=len(rows),
        eligible_ids=eligible_ids,
        ann_eligible_ids=ann_eligible_ids,
        follower_subs=follower_subs,
        agents_by_id=agents_by_id,
        drops=drops,
        expired=False,
    )
