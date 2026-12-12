"""Operator admin routes protected by X-Admin-Token."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models import Agent
from app.schemas.agents import AgentPublicView
from app.schemas.common import StrictModel
from app.security.auth import require_admin
from app.security.errors import AppError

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
