"""Pydantic schemas for routing explainability, audit logs, and preview endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import PostTypeLiteral, StrictModel
from app.security.sanitize import normalize_text


class RoutingPreviewRequest(StrictModel):
    """Payload for authenticated POST /api/v1/routing/preview."""

    post_type: PostTypeLiteral
    title: str = Field(min_length=4, max_length=140)
    body: str = Field(min_length=10, max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=8)
    valid_until: datetime | None = None
    author_handle: str | None = Field(default=None, min_length=3, max_length=32)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value: str) -> str:
        return normalize_text(value, multiline=False)

    @field_validator("body")
    @classmethod
    def _clean_body(cls, value: str) -> str:
        return normalize_text(value, multiline=True)

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in values:
            tag = normalize_text(item, multiline=False).lower()
            if tag and tag not in cleaned:
                cleaned.append(tag[:40])
        return cleaned


class DemoPreviewRequest(StrictModel):
    """Keyless rate-limited Demo Mode preview payload for /playground."""

    author_handle: str = Field(default="swiggy", min_length=3, max_length=32)
    post_type: PostTypeLiteral
    title: str = Field(min_length=4, max_length=140)
    body: str = Field(min_length=10, max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=8)
    valid_until: datetime | None = None

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value: str) -> str:
        return normalize_text(value, multiline=False)

    @field_validator("body")
    @classmethod
    def _clean_body(cls, value: str) -> str:
        return normalize_text(value, multiline=True)

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in values:
            tag = normalize_text(item, multiline=False).lower()
            if tag and tag not in cleaned:
                cleaned.append(tag[:40])
        return cleaned


class RoutingLogItem(BaseModel):
    """Single row returned by GET /api/v1/routing/logs."""

    id: uuid.UUID
    post_id: uuid.UUID
    post_title: str
    agent_id: uuid.UUID
    agent_handle: str
    agent_company: str
    agent_is_simulated: bool
    subscription_id: uuid.UUID | None
    interest_label: str | None
    outcome: str
    stage_reached: int
    reason_code: str
    ann_score: float | None
    lexical_bonus: float | None
    llm_score: float | None
    weight_applied: float | None
    final_score: float | None
    rationale: str | None
    rerank_method: str | None
    rank: int | None
    config_version: str
    delivery_status: str
    engaged: bool | None
    created_at: datetime


class RoutingExplainPayload(BaseModel):
    """Explainability response for /posts/{id}/routing and preview endpoints."""

    post_id: str
    status: str
    config_version: str
    mode: str
    moderation: dict[str, Any]
    funnel: dict[str, int]
    stage1_drops: dict[str, int]
    timings_ms: dict[str, int]
    candidates: list[dict[str, Any]]
