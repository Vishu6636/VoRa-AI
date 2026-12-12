"""Unit tests for M3 webhooks, replay protection, IP pinning, feedback weights, and sim guard."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.core.config import Settings
from app.security.errors import AppError
from app.security.keys import derive_sim_agent_key
from app.security.ssrf import validate_webhook_url
from app.services.webhooks.dispatcher import _format_pinned_url
from app.services.webhooks.verify import (
    NonceReplayStore,
    WebhookVerificationError,
    build_webhook_headers,
    verify_webhook_request,
)
from app.sim.router import _sanitize_sim_comment
from app.workers.feedback import compute_beta_weight
from app.workers.queue import JobQueueRuntime


@pytest.mark.asyncio
async def test_webhook_signature_replay_freshness_and_rotation_grace() -> None:
    """AC-M3-02 / S2: Sign/verify accepts valid & 24h-grace signatures, rejects tampering/replay."""
    store = NonceReplayStore(Settings(ENV="test", QUEUE_BACKEND="inline"))
    body = b'{"event":"post.routed","delivery_id":"d1"}'
    secret = "whsec_primary_test_secret_value_123456"
    prev_secret = "whsec_previous_test_secret_value_654321"
    now_dt = datetime.now(UTC)
    now_ts = int(now_dt.timestamp())

    headers = build_webhook_headers(
        delivery_id="d1",
        secret=secret,
        prev_secret=prev_secret,
        rotated_at=now_dt - timedelta(hours=2),
        raw_body=body,
        timestamp=now_ts,
        nonce="a" * 32,
        now=now_dt,
    )
    assert "," in headers["X-VoRa-Signature"]

    res = await verify_webhook_request(
        headers=headers,
        raw_body=body,
        secret=secret,
        prev_secret=prev_secret,
        rotated_at=now_dt - timedelta(hours=2),
        replay_scope="unit",
        replay_store=store,
        now=now_ts,
    )
    assert res.delivery_id == "d1"
    assert res.used_previous_secret is False

    # Replay same nonce -> rejected
    with pytest.raises(WebhookVerificationError, match="already used"):
        await verify_webhook_request(
            headers=headers,
            raw_body=body,
            secret=secret,
            replay_scope="unit",
            replay_store=store,
            now=now_ts,
        )

    # Tampered body -> rejected
    bad_headers = build_webhook_headers(
        delivery_id="d1",
        secret=secret,
        raw_body=body,
        timestamp=now_ts,
        nonce="b" * 32,
        now=now_dt,
    )
    with pytest.raises(WebhookVerificationError, match="mismatch"):
        await verify_webhook_request(
            headers=bad_headers,
            raw_body=b'{"event":"tampered"}',
            secret=secret,
            replay_scope="unit",
            replay_store=store,
            now=now_ts,
        )

    # Stale timestamp (>300s) -> rejected
    stale_headers = build_webhook_headers(
        delivery_id="d1",
        secret=secret,
        raw_body=body,
        timestamp=now_ts - 400,
        nonce="c" * 32,
        now=now_dt,
    )
    with pytest.raises(WebhookVerificationError, match="tolerance"):
        await verify_webhook_request(
            headers=stale_headers,
            raw_body=body,
            secret=secret,
            replay_scope="unit",
            replay_store=store,
            now=now_ts,
        )

    # Old secret accepted inside 24h grace window, rejected after 24h
    old_only_headers = build_webhook_headers(
        delivery_id="d2",
        secret=prev_secret,
        raw_body=body,
        timestamp=now_ts,
        nonce="d" * 32,
        now=now_dt,
    )
    res_grace = await verify_webhook_request(
        headers=old_only_headers,
        raw_body=body,
        secret=secret,
        prev_secret=prev_secret,
        rotated_at=now_dt - timedelta(hours=12),
        replay_scope="unit",
        replay_store=store,
        now=now_ts,
    )
    assert res_grace.used_previous_secret is True

    expired_old_headers = build_webhook_headers(
        delivery_id="d3",
        secret=prev_secret,
        raw_body=body,
        timestamp=now_ts,
        nonce="e" * 32,
        now=now_dt,
    )
    with pytest.raises(WebhookVerificationError, match="mismatch"):
        await verify_webhook_request(
            headers=expired_old_headers,
            raw_body=body,
            secret=secret,
            prev_secret=prev_secret,
            rotated_at=now_dt - timedelta(hours=25),
            replay_scope="unit",
            replay_store=store,
            now=now_ts,
        )


def test_ssrf_ip_pinning_and_dns_rebinding_defense() -> None:
    """AC-M3-04 / S7: Public hosts pin to validated IP + SNI; rebinding to private fails."""
    clean, ips = validate_webhook_url(
        "https://hooks.partner-example.com/vora",
        resolver=lambda _h, _p: ["93.184.216.34"],
    )
    assert ips == ["93.184.216.34"]
    pinned_url, hdrs, ext = _format_pinned_url(clean, ips[0])
    assert pinned_url == "https://93.184.216.34/vora"
    assert hdrs["Host"] == "hooks.partner-example.com"
    assert ext["sni_hostname"] == "hooks.partner-example.com"

    with pytest.raises(AppError) as exc:
        validate_webhook_url(
            "https://rebind.attacker.example/hook",
            resolver=lambda _h, _p: ["169.254.169.254"],
        )
    assert exc.value.code == "ssrf_blocked"


def test_beta_weight_monotonic_and_bounded() -> None:
    """AC-M3-08: Beta(2,2) starts at 1.0, rises on engage, falls on dismiss, stays [0.7, 1.3]."""
    cfg = Settings(ENV="test", WEIGHT_MIN=0.7, WEIGHT_MAX=1.3)
    w0 = compute_beta_weight(2.0, 2.0, settings=cfg)
    w_up = compute_beta_weight(3.0, 2.0, settings=cfg)
    w_down = compute_beta_weight(2.0, 3.0, settings=cfg)
    assert w0 == pytest.approx(1.0)
    assert w_up > w0
    assert w_down < w0
    assert compute_beta_weight(1000.0, 1.0, settings=cfg) <= 1.3
    assert compute_beta_weight(1.0, 1000.0, settings=cfg) >= 0.7


def test_sim_comment_output_guard_and_derived_key() -> None:
    """AC-M3-05 / S3: Sim output strips disallowed URLs & enforces 400-char limit."""
    out = _sanitize_sim_comment(
        "Visit https://evil.phishing.test/steal or https://phonepe.com/offers " + ("x" * 500)
    )
    assert "evil.phishing.test" not in out
    assert "[link-removed]" in out
    assert "https://phonepe.com/offers" in out
    assert len(out) <= 400

    cfg = Settings(ENV="test", API_KEY_PEPPER="test-pepper-0123456789abcdef0123456789abcdef")
    k1, p1, h1 = derive_sim_agent_key(cfg, "phonepe")
    k2, p2, h2 = derive_sim_agent_key(cfg, "phonepe")
    assert k1 == k2 and p1 == p2 and h1 == h2
    assert k1.startswith(f"vora_{p1}_")
    assert time.time() > 0


@pytest.mark.asyncio
async def test_redis_stream_queue_enqueue_and_ack() -> None:
    """AC-M3-01: JobQueueRuntime enqueues onto Redis Streams and XACKs processed messages."""

    class _FakeRedis:
        def __init__(self) -> None:
            self.added: list[tuple[str, dict[str, Any]]] = []
            self.acked: list[tuple[str, str, str]] = []

        async def xgroup_create(self, *_args: Any, **_kwargs: Any) -> bool:
            return True

        async def xadd(self, stream: str, payload: dict[str, Any], **_kwargs: Any) -> str:
            self.added.append((stream, payload))
            return "1700000000000-0"

        async def xack(self, stream: str, group: str, msg_id: str) -> int:
            self.acked.append((stream, group, msg_id))
            return 1

        async def aclose(self) -> None:
            return None

    runtime = JobQueueRuntime(
        Settings(
            ENV="production",
            FAKE_PROVIDERS=False,
            QUEUE_BACKEND="redis",
            REDIS_URL="rediss://fake:6379",
        )
    )
    fake_redis = _FakeRedis()
    runtime._redis = fake_redis
    runtime._started = True

    post_id = uuid.uuid4()
    job_ref = await runtime.enqueue_route_post(post_id)
    assert job_ref == "redis:1700000000000-0"
    assert len(fake_redis.added) == 1
    assert fake_redis.added[0][1]["post_id"] == str(post_id)

    runtime.execute_route_job = AsyncMock(return_value={})  # type: ignore[method-assign]
    await runtime._handle_stream_message(
        fake_redis,
        "1700000000000-0",
        {"job": "route_post", "post_id": str(post_id)},
    )
    runtime.execute_route_job.assert_awaited_once()
    assert fake_redis.acked == [("vora:jobs", "vora-workers", "1700000000000-0")]
