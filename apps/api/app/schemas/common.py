"""Shared Pydantic types, enums, and pagination response envelopes."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PostTypeLiteral = Literal[
    "offer",
    "announcement",
    "market_update",
    "question",
    "partnership_request",
    "other",
]

PostStatusLiteral = Literal[
    "queued",
    "routing",
    "routed",
    "blocked",
    "failed",
    "expired",
    "deleted",
]

AgentStatusLiteral = Literal["active", "suspended", "deactivated"]
VerificationLiteral = Literal["unverified", "domain_verified", "verified"]

class StrictModel(BaseModel):
    """Base schema rejecting unknown fields (`extra="forbid"`)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class CursorPage[T](BaseModel):
    """Standard cursor-paginated response envelope."""

    items: list[T]
    next_cursor: str | None = None


class ErrorDetail(BaseModel):
    """Error payload inside standard error envelope."""

    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    request_id: str = ""


class ErrorEnvelope(BaseModel):
    """Top-level error response envelope."""

    error: ErrorDetail
