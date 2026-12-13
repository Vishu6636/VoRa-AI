"""Hardware Desk REST API endpoints (/api/v1/hardware/*)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal, cast

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db
from app.hw.agent import HardwareDeskEngine, _effective_provider, clear_session_memory
from app.hw.registry import (
    TOOL_SPECS,
    discover_capabilities,
    list_fixture_profiles,
)
from app.hw.schemas import (
    HwCapabilitiesResponse,
    HwChatResponse,
    HwMessageCreateRequest,
    HwMessageView,
    HwMode,
    HwSessionCreateRequest,
    HwSessionView,
    HwToolCatalogItem,
    HwToolTraceEntry,
)
from app.models import HwMessage, HwSession
from app.security.auth import get_ip_hash, get_rate_limiter
from app.security.errors import AppError

router = APIRouter(prefix="/hardware", tags=["hardware"])


def _resolve_mode_profile(
    *,
    req_mode: str | None,
    req_profile: str | None,
) -> tuple[HwMode, str]:
    settings = get_settings()
    mode = cast(HwMode, req_mode or settings.HW_MODE)
    profile = req_profile or settings.HW_FIXTURE_PROFILE_DEFAULT
    if mode == "fixture":
        profiles = list_fixture_profiles()
        if profiles and profile not in profiles:
            raise AppError(
                404,
                "profile_not_found",
                f"Unknown hardware fixture profile '{profile}'. Available: {', '.join(profiles)}",
            )
    return mode, profile


@router.get("/capabilities", response_model=HwCapabilitiesResponse)
async def get_hardware_capabilities(
    request: Request,
    response: Response,
    mode: str | None = Query(default=None, pattern="^(live|fixture)$"),
    profile: str | None = Query(default=None, max_length=40),
) -> HwCapabilitiesResponse:
    """Report active mode, profile, provider, available/missing tools, and sudo status."""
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

    eff_mode, eff_profile = _resolve_mode_profile(req_mode=mode, req_profile=profile)
    caps = discover_capabilities(mode=eff_mode, profile=eff_profile, settings=settings)
    available = [name for name, c in caps.items() if c.available]
    missing = {name: (c.reason or "unavailable") for name, c in caps.items() if not c.available}
    provider = _effective_provider(requested_provider=None, settings=settings)
    return HwCapabilitiesResponse(
        mode=eff_mode,
        profile=eff_profile,
        simulated=(eff_mode == "fixture"),
        provider=provider,
        tools_available=available,
        tools_missing=missing,
        sudo_enabled=settings.HW_SUDO_ENABLED,
        available_profiles=list_fixture_profiles(),
    )


@router.get("/tools", response_model=list[HwToolCatalogItem])
async def list_hardware_tools(
    request: Request,
    response: Response,
    mode: str | None = Query(default=None, pattern="^(live|fixture)$"),
    profile: str | None = Query(default=None, max_length=40),
) -> list[HwToolCatalogItem]:
    """List allow-listed read-only hardware tools with runtime availability status."""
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

    eff_mode, eff_profile = _resolve_mode_profile(req_mode=mode, req_profile=profile)
    caps = discover_capabilities(mode=eff_mode, profile=eff_profile, settings=settings)
    return [
        HwToolCatalogItem(
            name=spec.name,
            description=spec.description,
            source=spec.source_label,
            requires_root=spec.requires_root,
            available=caps[spec.name].available,
            unavailable_reason=caps[spec.name].reason,
        )
        for spec in TOOL_SPECS
    ]


@router.post("/sessions", status_code=201, response_model=HwSessionView)
async def create_hardware_session(
    payload: HwSessionCreateRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> HwSessionView:
    """Create a persistent Hardware Desk conversation session."""
    settings = get_settings()
    rl_headers = await get_rate_limiter().enforce(
        route_class="hw",
        subject=get_ip_hash(request, settings),
        limit=settings.RL_HW_PER_MIN,
        window_s=60,
    )
    for k, v in rl_headers.items():
        response.headers[k] = v

    eff_mode, eff_profile = _resolve_mode_profile(
        req_mode=payload.mode, req_profile=payload.profile
    )
    session = HwSession(profile=eff_profile, mode=eff_mode)
    db.add(session)
    await db.commit()
    await db.refresh(session)

    provider = _effective_provider(requested_provider=None, settings=settings)
    return HwSessionView(
        id=session.id,
        profile=session.profile,
        mode=cast(HwMode, session.mode),
        simulated=(session.mode == "fixture"),
        provider=provider,
        created_at=session.created_at,
        last_active_at=session.last_active_at,
        messages=[],
    )


@router.get("/sessions/{session_id}", response_model=HwSessionView)
async def get_hardware_session(
    session_id: uuid.UUID,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> HwSessionView:
    """Fetch Hardware Desk session metadata and full message transcript."""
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

    session = (
        await db.execute(select(HwSession).where(HwSession.id == session_id))
    ).scalar_one_or_none()
    if session is None:
        raise AppError(404, "hw_session_not_found", "Hardware session not found")

    msgs = (
        await db.execute(
            select(HwMessage)
            .where(HwMessage.session_id == session_id)
            .order_by(HwMessage.id.asc())
        )
    ).scalars().all()
    provider = _effective_provider(requested_provider=None, settings=settings)
    return HwSessionView(
        id=session.id,
        profile=session.profile,
        mode=cast(HwMode, session.mode),
        simulated=(session.mode == "fixture"),
        provider=provider,
        created_at=session.created_at,
        last_active_at=session.last_active_at,
        messages=[
            HwMessageView(
                id=m.id,
                role=cast(Literal["user", "assistant"], m.role),
                content=m.content,
                tool_trace=(
                    [HwToolTraceEntry.model_validate(t) for t in m.tool_trace]
                    if m.tool_trace is not None
                    else None
                ),
                grounded=m.grounded,
                created_at=m.created_at,
            )
            for m in msgs
        ],
    )


@router.post("/sessions/{session_id}/messages", response_model=HwChatResponse)
async def ask_hardware_question(
    session_id: uuid.UUID,
    payload: HwMessageCreateRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> HwChatResponse:
    """Ask a hardware question in the session using tools, cache, and grounding verifier."""
    settings = get_settings()
    rl_headers = await get_rate_limiter().enforce(
        route_class="hw",
        subject=get_ip_hash(request, settings),
        limit=settings.RL_HW_PER_MIN,
        window_s=60,
    )
    for k, v in rl_headers.items():
        response.headers[k] = v

    session = (
        await db.execute(select(HwSession).where(HwSession.id == session_id))
    ).scalar_one_or_none()
    if session is None:
        raise AppError(404, "hw_session_not_found", "Hardware session not found")

    prior_rows = (
        await db.execute(
            select(HwMessage)
            .where(HwMessage.session_id == session_id)
            .order_by(HwMessage.id.desc())
            .limit(16)
        )
    ).scalars().all()
    history = [{"role": m.role, "content": m.content} for m in reversed(prior_rows)]

    engine = HardwareDeskEngine(settings)
    res = await engine.ask(
        session_id=str(session_id),
        question=payload.message,
        mode=cast(HwMode, session.mode),
        profile=session.profile,
        history=history,
    )

    user_msg = HwMessage(session_id=session_id, role="user", content=payload.message)
    asst_msg = HwMessage(
        session_id=session_id,
        role="assistant",
        content=res.answer,
        tool_trace=[t.model_dump(mode="json") for t in res.tool_trace],
        grounded=res.grounded,
    )
    session.last_active_at = datetime.now(UTC)
    db.add_all([user_msg, asst_msg, session])
    await db.commit()
    return res


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_hardware_session(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> Response:
    """Delete a Hardware Desk session and its transcript."""
    session = (
        await db.execute(select(HwSession).where(HwSession.id == session_id))
    ).scalar_one_or_none()
    if session is None:
        raise AppError(404, "hw_session_not_found", "Hardware session not found")
    clear_session_memory(str(session_id))
    await db.delete(session)
    await db.commit()
    return Response(status_code=204)
