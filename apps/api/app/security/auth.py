"""FastAPI authentication and rate-limit dependencies."""

from __future__ import annotations

import hmac
from datetime import UTC, datetime

from fastapi import Depends, Header, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models import Agent, SecurityEvent
from app.security.errors import AppError
from app.security.keys import (
    dummy_verify_timing,
    hash_ip,
    parse_api_key_prefix,
    verify_api_key_hash,
)
from app.security.rate_limit import RateLimiter

_rate_limiter_singleton: RateLimiter | None = None


def get_rate_limiter() -> RateLimiter:
    """Return shared RateLimiter instance."""
    global _rate_limiter_singleton
    if _rate_limiter_singleton is None:
        _rate_limiter_singleton = RateLimiter(get_settings())
    return _rate_limiter_singleton


def reset_rate_limiter() -> None:
    """Reset shared RateLimiter singleton (used in tests)."""
    global _rate_limiter_singleton
    _rate_limiter_singleton = None


def get_client_ip(request: Request) -> str:
    """Extract client IP respecting X-Forwarded-For on Render."""
    xff = request.headers.get("x-forwarded-for")
    if xff:
        first = xff.split(",", 1)[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "0.0.0.0"  # noqa: S104


def get_ip_hash(request: Request, settings: Settings | None = None) -> str:
    """Return salted SHA-256 hash of client IP."""
    cfg = settings or get_settings()
    return hash_ip(cfg, get_client_ip(request))


async def _log_security_event(
    db: AsyncSession,
    *,
    kind: str,
    severity: str,
    ip_hash: str | None = None,
    agent_id: object | None = None,
    ref_type: str | None = None,
    ref_id: object | None = None,
    detail: dict[str, object] | None = None,
) -> None:
    event = SecurityEvent(
        kind=kind,
        severity=severity,
        ip_hash=ip_hash,
        agent_id=agent_id,
        ref_type=ref_type,
        ref_id=ref_id,
        detail=detail or {},
    )
    db.add(event)
    await db.commit()


async def require_agent(
    request: Request,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    authorization: str | None = Header(default=None),
) -> Agent:
    """Authenticate an agent via Authorization: Bearer vora_<prefix>_<secret>."""
    settings = get_settings()
    limiter = get_rate_limiter()
    ip_hashed = get_ip_hash(request, settings)

    lock_ttl = await limiter.is_auth_locked(ip_hashed)
    if lock_ttl > 0:
        raise AppError(
            429,
            "rate_limited",
            "Too many failed authentication attempts",
            details={"retry_after_seconds": lock_ttl},
            headers={"Retry-After": str(lock_ttl)},
        )

    async def _fail(reason: str) -> AppError:
        lockout = await limiter.record_auth_failure(ip_hashed)
        await _log_security_event(
            db,
            kind="auth_fail",
            severity="warn" if lockout is None else "high",
            ip_hash=ip_hashed,
            detail={"reason": reason, "path": request.url.path},
        )
        if lockout is not None:
            return AppError(
                429,
                "rate_limited",
                "Too many failed authentication attempts",
                details={"retry_after_seconds": lockout},
                headers={"Retry-After": str(lockout)},
            )
        return AppError(401, "invalid_api_key", "Invalid or missing agent API key")

    if not authorization or not authorization.startswith("Bearer "):
        dummy_verify_timing(settings, "vora_00000000_invalid")
        raise await _fail("missing_bearer")

    token = authorization[len("Bearer ") :].strip()
    prefix = parse_api_key_prefix(token)
    if not prefix:
        dummy_verify_timing(settings, token)
        raise await _fail("malformed_key")

    res = await db.execute(select(Agent).where(Agent.api_key_prefix == prefix))
    agent = res.scalar_one_or_none()
    if agent is None:
        dummy_verify_timing(settings, token)
        raise await _fail("unknown_prefix")

    if not verify_api_key_hash(settings, token, agent.api_key_hash):
        raise await _fail("hash_mismatch")

    if agent.status != "active":
        raise AppError(
            403,
            "agent_inactive",
            f"Agent account is {agent.status}",
            details={"status": agent.status},
        )

    now = datetime.now(UTC)
    if agent.last_seen_at is None or (now - agent.last_seen_at).total_seconds() > 60:
        await db.execute(update(Agent).where(Agent.id == agent.id).values(last_seen_at=now))
        await db.commit()
    request.state.auth_agent_id = agent.id
    return agent


async def require_admin(
    request: Request,
    x_admin_token: str | None = Header(default=None),
) -> None:
    """Authenticate operator requests using X-Admin-Token."""
    settings = get_settings()
    expected = settings.ADMIN_TOKEN.strip()
    if not expected:
        raise AppError(503, "admin_unconfigured", "Admin token is not configured")
    if not x_admin_token or not hmac.compare_digest(x_admin_token.strip(), expected):
        raise AppError(401, "invalid_admin_token", "Invalid or missing admin token")
    request.state.is_admin = True
