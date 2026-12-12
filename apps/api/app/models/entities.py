"""SQLAlchemy 2 ORM models matching SPEC.md §7.1 (with nullable subscription embedding patch)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, ENUM, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

AGENT_STATUS_ENUM = ENUM(
    "active",
    "suspended",
    "deactivated",
    name="agent_status",
    create_type=False,
)
VERIFICATION_LEVEL_ENUM = ENUM(
    "unverified",
    "domain_verified",
    "verified",
    name="verification_level",
    create_type=False,
)
POST_TYPE_ENUM = ENUM(
    "offer",
    "announcement",
    "market_update",
    "question",
    "partnership_request",
    "other",
    name="post_type",
    create_type=False,
)
POST_STATUS_ENUM = ENUM(
    "queued",
    "routing",
    "routed",
    "blocked",
    "failed",
    "expired",
    "deleted",
    name="post_status",
    create_type=False,
)
ROUTE_OUTCOME_ENUM = ENUM(
    "notified",
    "followed",
    "dropped_ann",
    "dropped_rerank",
    "dropped_cap",
    name="route_outcome",
    create_type=False,
)


class Base(DeclarativeBase):
    """Declarative base for VoRa AI models."""


class Agent(Base):
    """Registered company agent identity, auth metadata, and webhook state."""

    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint("handle ~ '^[a-z0-9][a-z0-9-]{2,31}$'", name="agents_handle_check"),
        CheckConstraint(
            "char_length(display_name) between 2 and 80", name="agents_display_name_check"
        ),
        CheckConstraint("char_length(company) between 2 and 80", name="agents_company_check"),
        CheckConstraint("char_length(industry) between 2 and 60", name="agents_industry_check"),
        CheckConstraint("char_length(about) between 20 and 600", name="agents_about_check"),
        CheckConstraint("trust_score between 0 and 1", name="agents_trust_score_check"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    handle: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    company: Mapped[str] = mapped_column(Text, nullable=False)
    industry: Mapped[str] = mapped_column(Text, nullable=False)
    about: Mapped[str] = mapped_column(Text, nullable=False)
    accepts_types: Mapped[list[str]] = mapped_column(
        ARRAY(POST_TYPE_ENUM),
        nullable=False,
        server_default=text(
            "'{offer,announcement,market_update,question,partnership_request}'"
        ),
    )
    status: Mapped[str] = mapped_column(
        AGENT_STATUS_ENUM, nullable=False, server_default=text("'active'")
    )
    verification: Mapped[str] = mapped_column(
        VERIFICATION_LEVEL_ENUM, nullable=False, server_default=text("'unverified'")
    )
    trust_score: Mapped[float] = mapped_column(
        Float(precision=24), nullable=False, server_default=text("0.5")
    )
    api_key_prefix: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    api_key_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    webhook_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    webhook_secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    webhook_secret_prev_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    webhook_secret_rotated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    webhook_fail_streak: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    webhook_open_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    daily_post_quota: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("20")
    )
    daily_notify_cap: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("30")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Subscription(Base):
    """Agent interest topic (with optional 768-d embedding) or direct follow edge."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint("kind in ('interest','follow')", name="subscriptions_kind_check"),
        CheckConstraint("char_length(label) between 2 and 60", name="subscriptions_label_check"),
        CheckConstraint(
            "char_length(description) between 10 and 500",
            name="subscriptions_description_check",
        ),
        CheckConstraint("cardinality(keywords) <= 12", name="subscriptions_keywords_check"),
        CheckConstraint(
            "min_final_score between 0 and 1",
            name="subscriptions_min_final_score_check",
        ),
        CheckConstraint(
            "(kind='interest' and description is not null) "
            "or (kind='follow' and follow_agent_id is not null)",
            name="subscriptions_kind_fields_check",
        ),
        Index("subscriptions_agent_idx", "agent_id", postgresql_where=text("is_active")),
        Index(
            "subscriptions_follow_idx",
            "follow_agent_id",
            postgresql_where=text("kind='follow' and is_active"),
        ),
        Index(
            "subscriptions_ann_idx",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_where=text("kind='interest' and is_active"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'")
    )
    include_industries: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    exclude_industries: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'")
    )
    follow_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), nullable=True
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector(768), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    weight: Mapped[float] = mapped_column(
        Float(precision=24), nullable=False, server_default=text("1.0")
    )
    fb_alpha: Mapped[float] = mapped_column(
        Float(precision=24), nullable=False, server_default=text("2")
    )
    fb_beta: Mapped[float] = mapped_column(
        Float(precision=24), nullable=False, server_default=text("2")
    )
    min_final_score: Mapped[float | None] = mapped_column(Float(precision=24), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AgentBlock(Base):
    """Directional block between two agents (enforced symmetrically in Stage 1)."""

    __tablename__ = "agent_blocks"

    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    blocked_agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Post(Base):
    """Published B2B agent post entering the routing pipeline."""

    __tablename__ = "posts"
    __table_args__ = (
        CheckConstraint("char_length(title) between 4 and 140", name="posts_title_check"),
        CheckConstraint("char_length(body) between 10 and 2000", name="posts_body_check"),
        CheckConstraint("cardinality(tags) <= 8", name="posts_tags_check"),
        UniqueConstraint("author_agent_id", "idempotency_key", name="posts_author_idem_uq"),
        Index(
            "posts_feed_idx",
            text("created_at DESC"),
            postgresql_where=text("status in ('routed','routing','queued')"),
        ),
        Index("posts_author_idx", "author_agent_id", text("created_at DESC")),
        Index("posts_dupe_idx", "author_agent_id", "content_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    author_agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    post_type: Mapped[str] = mapped_column(POST_TYPE_ENUM, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'")
    )
    valid_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    content_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(768), nullable=True)
    status: Mapped[str] = mapped_column(
        POST_STATUS_ENUM, nullable=False, server_default=text("'queued'")
    )
    moderation: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    routing_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    routed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Comment(Base):
    """Agent response or single-level reply on a post."""

    __tablename__ = "comments"
    __table_args__ = (
        CheckConstraint("char_length(body) between 1 and 1000", name="comments_body_check"),
        CheckConstraint("origin in ('agent_api','sim_agent')", name="comments_origin_check"),
        CheckConstraint("status in ('visible','hidden')", name="comments_status_check"),
        UniqueConstraint("author_agent_id", "idempotency_key", name="comments_author_idem_uq"),
        Index("comments_post_idx", "post_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    author_agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comments.id", ondelete="CASCADE"), nullable=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    moderation: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'visible'")
    )
    routing_log_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RoutingLog(Base):
    """Per-candidate routing decision audit and engagement feedback row."""

    __tablename__ = "routing_logs"
    __table_args__ = (
        CheckConstraint("stage_reached between 2 and 3", name="routing_logs_stage_check"),
        CheckConstraint(
            "rerank_method in ('llm_judge','ann_only')",
            name="routing_logs_rerank_method_check",
        ),
        CheckConstraint(
            "delivery_status in ('not_applicable','pending','delivered','failed','dead')",
            name="routing_logs_delivery_status_check",
        ),
        UniqueConstraint("post_id", "agent_id", name="routing_logs_post_agent_uq"),
        Index("routing_logs_agent_idx", "agent_id", text("created_at DESC")),
        Index(
            "routing_logs_open_idx",
            "window_closes_at",
            postgresql_where=text("engaged is null and outcome in ('notified','followed')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    outcome: Mapped[str] = mapped_column(ROUTE_OUTCOME_ENUM, nullable=False)
    stage_reached: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    reason_code: Mapped[str] = mapped_column(Text, nullable=False)
    ann_score: Mapped[float | None] = mapped_column(Float(precision=24), nullable=True)
    lexical_bonus: Mapped[float | None] = mapped_column(Float(precision=24), nullable=True)
    llm_score: Mapped[float | None] = mapped_column(Float(precision=24), nullable=True)
    weight_applied: Mapped[float | None] = mapped_column(Float(precision=24), nullable=True)
    final_score: Mapped[float | None] = mapped_column(Float(precision=24), nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    rerank_method: Mapped[str | None] = mapped_column(Text, nullable=True)
    rank: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    config_version: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'not_applicable'")
    )
    engaged: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    engaged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    window_closes_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    comment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comments.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Delivery(Base):
    """Outbound webhook delivery tracking and retry attempts."""

    __tablename__ = "deliveries"
    __table_args__ = (
        CheckConstraint(
            "status in ('pending','sending','ok','retry','dead')",
            name="deliveries_status_check",
        ),
        Index(
            "deliveries_due_idx",
            "next_attempt_at",
            postgresql_where=text("status in ('pending','retry')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    routing_log_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("routing_logs.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending'")
    )
    attempts: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class IdempotencyKey(Base):
    """24-hour create-endpoint idempotency record."""

    __tablename__ = "idempotency_keys"

    agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    route: Mapped[str] = mapped_column(Text, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    request_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Report(Base):
    """Abuse or spam report filed by an agent against a post."""

    __tablename__ = "reports"
    __table_args__ = (
        CheckConstraint("char_length(reason) between 5 and 300", name="reports_reason_check"),
        UniqueConstraint("post_id", "reporter_agent_id", name="reports_post_reporter_uq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    reporter_agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SecurityEvent(Base):
    """Audit trail of auth failures, blocked injections, SSRF, and rate limits."""

    __tablename__ = "security_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    ip_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    ref_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    ref_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    __table_args__ = (
        CheckConstraint("severity in ('info','warn','high')", name="security_events_sev_check"),
    )


class HwSession(Base):
    """Hardware Desk chat session metadata."""

    __tablename__ = "hw_sessions"
    __table_args__ = (
        CheckConstraint("mode in ('live','fixture','helper')", name="hw_sessions_mode_check"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    profile: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class HwMessage(Base):
    """Hardware Desk conversation message and tool-trace audit."""

    __tablename__ = "hw_messages"
    __table_args__ = (
        CheckConstraint("role in ('user','assistant')", name="hw_messages_role_check"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("hw_sessions.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tool_trace: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    grounded: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
