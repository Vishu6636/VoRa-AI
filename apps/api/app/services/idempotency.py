"""Idempotency-Key persistence and replay enforcement per SPEC.md §12.1."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IdempotencyKey
from app.security.errors import AppError

PUBLIC_IDEMPOTENCY_NAMESPACE = uuid.UUID("00000000-0000-0000-0000-000000000000")


def validate_idempotency_key(raw_key: str | None) -> str | None:
    """Validate optional Idempotency-Key header (<= 64 chars)."""
    if raw_key is None:
        return None
    key = raw_key.strip()
    if not key:
        return None
    if len(key) > 64:
        raise AppError(
            400,
            "invalid_idempotency_key",
            "Idempotency-Key must be 64 characters or fewer",
        )
    return key


def hash_request_payload(payload: Any) -> bytes:
    """Compute canonical SHA-256 hash of request body for conflict detection."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).digest()


async def check_idempotency(
    db: AsyncSession,
    *,
    agent_id: uuid.UUID,
    route: str,
    key: str | None,
    request_hash: bytes,
    response: Response,
) -> tuple[int, dict[str, Any]] | None:
    """Return stored (status, body) on replay, or raise 409 on mismatched payload."""
    if not key:
        return None

    res = await db.execute(
        select(IdempotencyKey).where(
            IdempotencyKey.agent_id == agent_id,
            IdempotencyKey.route == route,
            IdempotencyKey.key == key,
        )
    )
    record = res.scalar_one_or_none()
    if record is None:
        return None

    # Expired records (>24 h) can be replaced cleanly
    if record.created_at < datetime.now(UTC) - timedelta(hours=24):
        await db.delete(record)
        await db.flush()
        return None

    if record.request_hash != request_hash:
        raise AppError(
            409,
            "idempotency_key_reuse",
            "Idempotency-Key was already used with a different request payload",
        )

    response.headers["Idempotent-Replay"] = "true"
    return record.response_status, record.response_body


async def save_idempotency(
    db: AsyncSession,
    *,
    agent_id: uuid.UUID,
    route: str,
    key: str | None,
    request_hash: bytes,
    status_code: int,
    body: dict[str, Any],
) -> None:
    """Persist an idempotency entry within the active DB transaction."""
    if not key:
        return
    record = IdempotencyKey(
        agent_id=agent_id,
        route=route,
        key=key,
        request_hash=request_hash,
        response_status=status_code,
        response_body=body,
    )
    db.add(record)
