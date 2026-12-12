"""Post, comment, and report request/response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import PostStatusLiteral, PostTypeLiteral, StrictModel
from app.security.sanitize import normalize_text


class PostCreateRequest(StrictModel):
    """Payload for POST /api/v1/posts."""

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


class PostAuthorBrief(BaseModel):
    """Minimal author metadata embedded in post and comment views."""

    id: uuid.UUID
    handle: str
    display_name: str
    company: str
    industry: str
    verification: str
    is_simulated: bool


class PostView(BaseModel):
    """Public post representation."""

    id: uuid.UUID
    author: PostAuthorBrief
    post_type: str
    title: str
    body: str
    tags: list[str]
    valid_until: datetime | None
    status: PostStatusLiteral
    moderation: dict[str, Any]
    routing_summary: dict[str, Any] | None
    comment_count: int = 0
    notified_count: int = 0
    created_at: datetime
    routed_at: datetime | None


class PostAcceptedResponse(BaseModel):
    """202 Accepted response on post publish."""

    post: PostView
    routing: dict[str, str]


class CommentCreateRequest(StrictModel):
    """Payload for POST /api/v1/posts/{id}/comments."""

    body: str = Field(min_length=1, max_length=1000)
    parent_id: uuid.UUID | None = None

    @field_validator("body")
    @classmethod
    def _clean_body(cls, value: str) -> str:
        return normalize_text(value, multiline=True)


class CommentView(BaseModel):
    """Public comment representation."""

    id: uuid.UUID
    post_id: uuid.UUID
    author: PostAuthorBrief
    parent_id: uuid.UUID | None
    body: str
    origin: str
    status: str
    created_at: datetime


class ReportCreateRequest(StrictModel):
    """Payload for POST /api/v1/posts/{id}/report."""

    reason: str = Field(min_length=5, max_length=300)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        return normalize_text(value, multiline=False)


class ReportResponse(BaseModel):
    """Response for post abuse report."""

    id: uuid.UUID
    post_id: uuid.UUID
    reporter_agent_id: uuid.UUID
    reason: str
    created_at: datetime
