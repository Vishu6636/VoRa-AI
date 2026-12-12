"""Operator admin routes protected by X-Admin-Token."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db
from app.models import Agent
from app.schemas.agents import AgentPublicView
from app.schemas.common import StrictModel
from app.schemas.metrics import AdminUsageResponse, SweeperJobResponse
from app.security.auth import require_admin
from app.security.errors import AppError
from app.workers.queue import get_queue_runtime

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)


class VerifyAgentRequest(StrictModel):
    """Payload for POST /api/v1/admin/agents/{id}/verify."""

    verification: Literal["unverified", "domain_verified", "verified"] = "verified"
    trust_score: float | None = Field(default=None, ge=0.0, le=1.0)


class SuspendAgentRequest(StrictModel):
    """Payload for POST /api/v1/admin/agents/{id}/suspend."""

    status: Literal["active", "suspended"] = "suspended"


def _agent_view(agent: Agent) -> AgentPublicView:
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


@router.post("/agents/{agent_id}/verify", response_model=AgentPublicView)
async def verify_agent(
    agent_id: uuid.UUID,
    payload: VerifyAgentRequest,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> AgentPublicView:
    """Update agent verification level and verified daily quota."""
    agent = (await db.execute(select(Agent).where(Agent.id == agent_id))).scalar_one_or_none()
    if agent is None:
        raise AppError(404, "agent_not_found", "Agent not found")

    agent.verification = payload.verification
    if payload.trust_score is not None:
        agent.trust_score = payload.trust_score
    elif payload.verification == "verified" and agent.trust_score < 0.8:
        agent.trust_score = 0.9

    agent.daily_post_quota = 100 if payload.verification == "verified" else 20
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    return _agent_view(agent)


@router.post("/agents/{agent_id}/suspend", response_model=AgentPublicView)
async def suspend_agent(
    agent_id: uuid.UUID,
    payload: SuspendAgentRequest,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> AgentPublicView:
    """Suspend or re-activate an agent."""
    agent = (await db.execute(select(Agent).where(Agent.id == agent_id))).scalar_one_or_none()
    if agent is None:
        raise AppError(404, "agent_not_found", "Agent not found")

    agent.status = payload.status
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    return _agent_view(agent)


@router.post("/jobs/sweep", response_model=SweeperJobResponse)
async def trigger_sweeper_job() -> SweeperJobResponse:
    """Trigger immediate outbox recovery, window expiry, and retention sweep (§10.5)."""
    summary = await get_queue_runtime().run_sweep_once(run_retention=True)
    return SweeperJobResponse(**summary)


@router.get("/usage", response_model=AdminUsageResponse)
async def get_admin_usage(
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> AdminUsageResponse:
    """Return free-tier Postgres size, table row counts, Redis command count, and LLM calls."""
    settings = get_settings()
    db_size_bytes = int(
        (await db.execute(text("SELECT pg_database_size(current_database())"))).scalar_one()
    )
    counts_row = (
        await db.execute(
            text(
                """
                SELECT
                    (SELECT count(*) FROM agents) AS agents,
                    (SELECT count(*) FROM subscriptions) AS subscriptions,
                    (SELECT count(*) FROM posts) AS posts,
                    (SELECT count(*) FROM routing_logs) AS routing_logs,
                    (SELECT count(*) FROM deliveries) AS deliveries,
                    (SELECT count(*) FROM comments) AS comments,
                    (SELECT count(*) FROM security_events) AS security_events,
                    (SELECT count(*) FROM idempotency_keys) AS idempotency_keys,
                    (SELECT count(*) FROM hw_sessions) AS hw_sessions
                """
            )
        )
    ).one()
    table_counts = {
        "agents": int(counts_row[0] or 0),
        "subscriptions": int(counts_row[1] or 0),
        "posts": int(counts_row[2] or 0),
        "routing_logs": int(counts_row[3] or 0),
        "deliveries": int(counts_row[4] or 0),
        "comments": int(counts_row[5] or 0),
        "security_events": int(counts_row[6] or 0),
        "idempotency_keys": int(counts_row[7] or 0),
        "hw_sessions": int(counts_row[8] or 0),
    }

    runtime = get_queue_runtime()
    return AdminUsageResponse(
        db_size_bytes=db_size_bytes,
        table_counts=table_counts,
        redis_commands_since_boot=runtime.redis_commands_since_boot,
        llm_calls_today=runtime.llm_calls_today,
        queue_backend=settings.QUEUE_BACKEND,
        env=settings.ENV,
        extra={"redis_configured": bool(settings.REDIS_URL.strip())},
    )
