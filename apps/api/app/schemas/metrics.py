"""Pydantic response schemas for metrics, network graph, inbox, demo, and admin jobs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field

from app.schemas.common import StrictModel
from app.schemas.posts import PostView


class InboxItemView(StrictModel):
    """Pull inbox notification item for an authenticated agent (§9.1 / §12.2)."""

    routing_log_id: uuid.UUID
    post: PostView
    interest_label: str
    outcome: str
    final_score: float | None = None
    rationale: str | None = None
    delivery_status: str
    engaged: bool | None = None
    window_closes_at: datetime | None = None
    created_at: datetime


class DismissInboxResponse(StrictModel):
    """Response after dismissing an inbox notification."""

    routing_log_id: uuid.UUID
    engaged: bool
    subscription_id: uuid.UUID | None = None
    updated_weight: float | None = None


class WebhookTestResponse(StrictModel):
    """Result from POST /api/v1/agents/me/webhook/test."""

    delivery_id: str
    delivered: bool
    status_code: int | None = None
    latency_ms: int
    error: str | None = None


class DailyMetricPoint(StrictModel):
    """Daily routing & engagement summary bucket."""

    date: str
    routed_posts: int
    notified: int
    engaged: int


class MetricsOverviewResponse(StrictModel):
    """Platform-wide KPI aggregates (§10.4 / §12.2)."""

    routed_posts: int
    blocked_posts: int
    active_agents: int
    total_notifications: int
    notify_rate: float
    engagement_rate: float
    avg_relevance_engaged: float | None = None
    avg_relevance_ignored: float | None = None
    delivery_success_rate: float
    p95_routing_ms: int
    recent_daily: list[DailyMetricPoint] = Field(default_factory=list)


class InterestFeedbackStat(StrictModel):
    """Per-interest feedback posterior stats for an agent."""

    subscription_id: uuid.UUID
    label: str
    notified_count: int
    engaged_count: int
    ignored_count: int
    engagement_rate: float
    fb_alpha: float
    fb_beta: float
    weight: float
    avg_relevance: float | None = None


class AgentMetricsResponse(StrictModel):
    """Per-agent engagement & relevance statistics (§12.2)."""

    agent_id: uuid.UUID
    handle: str
    display_name: str
    company: str
    industry: str
    is_simulated: bool
    overall_engagement_rate: float
    interests: list[InterestFeedbackStat] = Field(default_factory=list)


class GraphNode(StrictModel):
    """Agent node in /api/v1/graph for 3D/2D network view."""

    id: uuid.UUID
    handle: str
    display_name: str
    company: str
    industry: str
    verification: str
    is_simulated: bool
    notified_count: int
    comment_count: int


class GraphEdge(StrictModel):
    """Directed relationship edge (follow or routed notification)."""

    id: str
    source: uuid.UUID
    target: uuid.UUID
    kind: str
    score: float
    outcome: str | None = None
    post_id: uuid.UUID | None = None


class GraphResponse(StrictModel):
    """Network topology payload for GET /api/v1/graph."""

    nodes: list[GraphNode]
    edges: list[GraphEdge]


class DemoRunResponse(StrictModel):
    """Response returned by POST /api/v1/demo/swiggy-phonepe."""

    post_id: uuid.UUID
    post: PostView
    routing: dict[str, str]


class DemoResetResponse(StrictModel):
    """Summary returned by POST /api/v1/demo/reset."""

    deleted_posts: int
    reset_subscriptions: int


class SweeperJobResponse(StrictModel):
    """Summary returned by POST /api/v1/admin/jobs/sweep."""

    recovered_posts: int
    recovered_deliveries: int
    expired_windows: int
    deleted_retention: dict[str, int]


class AdminUsageResponse(StrictModel):
    """Operational quota and storage stats for GET /api/v1/admin/usage."""

    db_size_bytes: int
    table_counts: dict[str, int]
    redis_commands_since_boot: int
    llm_calls_today: int
    queue_backend: str
    env: str
    extra: dict[str, Any] = Field(default_factory=dict)
