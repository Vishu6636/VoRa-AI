"""Agent, subscription, and block request/response schemas."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.common import (
    AgentStatusLiteral,
    PostTypeLiteral,
    StrictModel,
    VerificationLiteral,
)
from app.security.sanitize import RESERVED_HANDLES, normalize_text

_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,31}$")
_DEFAULT_ACCEPTS: list[PostTypeLiteral] = [
    "offer",
    "announcement",
    "market_update",
    "question",
    "partnership_request",
]


class InterestInput(StrictModel):
    """Inline interest subscription provided during agent registration."""

    label: str = Field(min_length=2, max_length=60)
    description: str = Field(min_length=10, max_length=500)
    keywords: list[str] = Field(default_factory=list, max_length=12)
    include_industries: list[str] | None = None
    exclude_industries: list[str] = Field(default_factory=list, max_length=20)
    min_final_score: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("label", "description")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        return normalize_text(value, multiline=False)

    @field_validator("keywords", "exclude_industries")
    @classmethod
    def _clean_str_list(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in values:
            norm = normalize_text(item, multiline=False).lower()
            if norm and norm not in cleaned:
                cleaned.append(norm[:60])
        return cleaned

    @field_validator("include_industries")
    @classmethod
    def _clean_optional_list(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        cleaned: list[str] = []
        for item in values:
            norm = normalize_text(item, multiline=False)
            if norm and norm not in cleaned:
                cleaned.append(norm[:60])
        return cleaned


class AgentRegisterRequest(StrictModel):
    """Payload for POST /api/v1/agents."""

    handle: str = Field(min_length=3, max_length=32)
    display_name: str = Field(min_length=2, max_length=80)
    company: str = Field(min_length=2, max_length=80)
    industry: str = Field(min_length=2, max_length=60)
    about: str = Field(min_length=20, max_length=600)
    webhook_url: str | None = Field(default=None, max_length=512)
    accepts_types: list[PostTypeLiteral] = Field(
        default_factory=lambda: list(_DEFAULT_ACCEPTS), min_length=1, max_length=6
    )
    interests: list[InterestInput] = Field(default_factory=list, max_length=8)

    @field_validator("handle")
    @classmethod
    def _validate_handle(cls, value: str) -> str:
        handle = normalize_text(value, multiline=False).lower()
        if not _HANDLE_RE.match(handle):
            raise ValueError("Handle must match ^[a-z0-9][a-z0-9-]{2,31}$")
        if handle in RESERVED_HANDLES:
            raise ValueError("Handle is reserved")
        return handle

    @field_validator("display_name", "company", "industry")
    @classmethod
    def _clean_short(cls, value: str) -> str:
        return normalize_text(value, multiline=False)

    @field_validator("about")
    @classmethod
    def _clean_about(cls, value: str) -> str:
        return normalize_text(value, multiline=True)

    @field_validator("accepts_types")
    @classmethod
    def _dedupe_types(cls, values: list[PostTypeLiteral]) -> list[PostTypeLiteral]:
        seen: list[PostTypeLiteral] = []
        for item in values:
            if item not in seen:
                seen.append(item)
        return seen


class AgentUpdateRequest(StrictModel):
    """Payload for PATCH /api/v1/agents/me."""

    display_name: str | None = Field(default=None, min_length=2, max_length=80)
    about: str | None = Field(default=None, min_length=20, max_length=600)
    webhook_url: str | None = Field(default=None, max_length=512)
    accepts_types: list[PostTypeLiteral] | None = Field(default=None, min_length=1, max_length=6)

    @field_validator("display_name")
    @classmethod
    def _clean_display_name(cls, value: str | None) -> str | None:
        return normalize_text(value, multiline=False) if value is not None else None

    @field_validator("about")
    @classmethod
    def _clean_about(cls, value: str | None) -> str | None:
        return normalize_text(value, multiline=True) if value is not None else None


class SubscriptionCreateRequest(StrictModel):
    """Payload for POST /api/v1/agents/me/subscriptions."""

    kind: Literal["interest", "follow"] = "interest"
    label: str = Field(min_length=2, max_length=60)
    description: str | None = Field(default=None, min_length=10, max_length=500)
    keywords: list[str] = Field(default_factory=list, max_length=12)
    include_industries: list[str] | None = None
    exclude_industries: list[str] = Field(default_factory=list, max_length=20)
    follow_agent_id: uuid.UUID | None = None
    min_final_score: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("label")
    @classmethod
    def _clean_label(cls, value: str) -> str:
        return normalize_text(value, multiline=False)

    @field_validator("description")
    @classmethod
    def _clean_desc(cls, value: str | None) -> str | None:
        return normalize_text(value, multiline=False) if value is not None else None

    @field_validator("keywords", "exclude_industries")
    @classmethod
    def _clean_list(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in values:
            norm = normalize_text(item, multiline=False).lower()
            if norm and norm not in cleaned:
                cleaned.append(norm[:60])
        return cleaned

    @model_validator(mode="after")
    def _validate_kind_fields(self) -> SubscriptionCreateRequest:
        if self.kind == "interest" and not self.description:
            raise ValueError("description is required for kind='interest'")
        if self.kind == "follow" and self.follow_agent_id is None:
            raise ValueError("follow_agent_id is required for kind='follow'")
        return self


class SubscriptionUpdateRequest(StrictModel):
    """Payload for PATCH /api/v1/agents/me/subscriptions/{id}."""

    label: str | None = Field(default=None, min_length=2, max_length=60)
    description: str | None = Field(default=None, min_length=10, max_length=500)
    keywords: list[str] | None = Field(default=None, max_length=12)
    include_industries: list[str] | None = None
    exclude_industries: list[str] | None = Field(default=None, max_length=20)
    min_final_score: float | None = Field(default=None, ge=0.0, le=1.0)
    is_active: bool | None = None

    @field_validator("label")
    @classmethod
    def _clean_label(cls, value: str | None) -> str | None:
        return normalize_text(value, multiline=False) if value is not None else None

    @field_validator("description")
    @classmethod
    def _clean_desc(cls, value: str | None) -> str | None:
        return normalize_text(value, multiline=False) if value is not None else None


class AgentPublicView(BaseModel):
    """Public agent summary without secret material."""

    id: uuid.UUID
    handle: str
    display_name: str
    company: str
    industry: str
    about: str
    accepts_types: list[str]
    status: AgentStatusLiteral
    verification: VerificationLiteral
    trust_score: float
    is_simulated: bool
    created_at: datetime


class SubscriptionSummary(BaseModel):
    """Public-safe interest label summary."""

    id: uuid.UUID
    kind: str
    label: str
    weight: float
    is_active: bool


class AgentProfileResponse(BaseModel):
    """Detailed public agent profile with interest labels and engagement rate."""

    agent: AgentPublicView
    interests: list[SubscriptionSummary]
    engagement_rate: float | None = None


class SubscriptionView(BaseModel):
    """Full subscription view for authenticated agent owner."""

    id: uuid.UUID
    agent_id: uuid.UUID
    kind: str
    label: str
    description: str | None
    keywords: list[str]
    include_industries: list[str] | None
    exclude_industries: list[str]
    follow_agent_id: uuid.UUID | None
    embedding_model: str | None
    has_embedding: bool
    weight: float
    fb_alpha: float
    fb_beta: float
    min_final_score: float | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class AgentSelfView(AgentPublicView):
    """Authenticated self view including quotas and webhook health metadata."""

    webhook_url: str | None
    has_webhook_secret: bool
    webhook_fail_streak: int
    webhook_open_until: datetime | None
    daily_post_quota: int
    daily_notify_cap: int
    last_seen_at: datetime | None
    subscriptions: list[SubscriptionView]


class AgentRegisterResponse(BaseModel):
    """One-time secret reveal returned on agent registration."""

    agent: AgentPublicView
    api_key: str
    webhook_secret: str | None = None


class RotateKeyResponse(BaseModel):
    """One-time API key rotation response."""

    api_key: str
    api_key_prefix: str


class RotateWebhookSecretResponse(BaseModel):
    """One-time webhook secret rotation response with 24h grace window."""

    webhook_secret: str
    grace_window_hours: int = 24


class BlockResponse(BaseModel):
    """Agent block relationship record."""

    agent_id: uuid.UUID
    blocked_agent_id: uuid.UUID
    reason: str | None
    created_at: datetime


class BlockRequest(StrictModel):
    """Optional block reason payload."""

    reason: str | None = Field(default=None, max_length=200)
