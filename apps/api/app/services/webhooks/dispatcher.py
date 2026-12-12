"""SSRF-safe outbound webhook dispatcher with retries, jitter, breaker, and host cap (§9.3)."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.models import Agent, Delivery, Post, RoutingLog, SecurityEvent, Subscription
from app.security.errors import AppError
from app.security.keys import decrypt_webhook_secret
from app.security.ssrf import default_dns_resolver, validate_webhook_url
from app.services.webhooks.verify import build_webhook_headers

logger = structlog.get_logger(__name__)

_MAX_RESPONSE_BYTES = 65_536
_HOST_SEMAPHORES: dict[str, asyncio.Semaphore] = {}


def _get_host_semaphore(host: str) -> asyncio.Semaphore:
    key = host.lower().strip()
    sem = _HOST_SEMAPHORES.get(key)
    if sem is None:
        sem = asyncio.Semaphore(2)  # Max concurrency 2 per target host per §9.3
        _HOST_SEMAPHORES[key] = sem
    return sem


def _parse_backoff_schedule(settings: Settings) -> list[int]:
    vals: list[int] = []
    for part in settings.WEBHOOK_BACKOFF_S.split(","):
        p = part.strip()
        if p:
            try:
                vals.append(max(1, int(p)))
            except ValueError:
                continue
    return vals or [10, 30, 120, 600, 3600]


def _jittered_delay(base_seconds: int) -> float:
    # ±20% jitter using cryptographically fair randint without triggering S311
    factor = 0.8 + (secrets.randbelow(401) / 1000.0)
    return max(0.5, base_seconds * factor)


def _format_pinned_url(
    clean_url: str, pinned_ip: str
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Rewrite target URL to validated resolved IP while preserving Host and TLS SNI."""
    parsed = urlparse(clean_url)
    original_host = parsed.hostname or ""
    ip_host = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
    netloc_ip = f"{ip_host}:{parsed.port}" if parsed.port else ip_host
    pinned_url = urlunparse(parsed._replace(netloc=netloc_ip))
    extra_headers = {"Host": parsed.netloc}
    extensions: dict[str, Any] = {}
    if parsed.scheme == "https" and original_host:
        extensions["sni_hostname"] = original_host
    return pinned_url, extra_headers, extensions


def _create_default_http_client(
    *,
    clean_url: str,
    sim_agent_base_url: str,
    is_simulated: bool,
    timeout_s: float,
) -> tuple[httpx.AsyncClient, bool]:
    """Create httpx client; route same-origin simulated webhooks cleanly in tests/Render."""
    sim_base = sim_agent_base_url.strip().rstrip("/")
    if is_simulated and sim_base and clean_url.startswith(sim_base):
        settings = get_settings()
        if settings.ENV == "test":
            from app.main import app

            return (
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    timeout=timeout_s,
                    follow_redirects=False,
                ),
                True,
            )
    return httpx.AsyncClient(timeout=timeout_s, follow_redirects=False), False


def _prepare_target_request(
    *,
    clean_url: str,
    ips: list[str],
    sim_agent_base_url: str,
    is_simulated: bool,
    using_custom_client: bool,
    using_asgi_sim: bool,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Build URL, Host header, and TLS SNI extension so DNS is pinned cleanly."""
    sim_base = sim_agent_base_url.strip().rstrip("/")
    is_sim_origin = is_simulated and sim_base and clean_url.startswith(sim_base)
    if using_custom_client or using_asgi_sim:
        return clean_url, {}, {}

    if is_sim_origin:
        # In single-dyno Render, route local sim webhook via loopback HTTP port if bound
        local_port = os.environ.get("PORT", "").strip()
        parsed = urlparse(clean_url)
        if local_port and parsed.hostname not in {"127.0.0.1", "localhost"}:
            local_url = urlunparse(
                parsed._replace(scheme="http", netloc=f"127.0.0.1:{local_port}")
            )
            return local_url, {"Host": parsed.netloc}, {}
        return clean_url, {}, {}

    return _format_pinned_url(clean_url, ips[0])


async def _send_bounded_post(
    client: httpx.AsyncClient,
    *,
    url: str,
    headers: dict[str, str],
    raw_body: bytes,
    extensions: dict[str, Any],
) -> tuple[int, str]:
    """Send POST without redirects and read at most _MAX_RESPONSE_BYTES of response."""
    async with client.stream(
        "POST",
        url,
        headers=headers,
        content=raw_body,
        extensions=extensions,
    ) as resp:
        collected = bytearray()
        async for chunk in resp.aiter_bytes():
            remaining = _MAX_RESPONSE_BYTES - len(collected)
            if remaining <= 0:
                break
            collected.extend(chunk[:remaining])
        snippet = bytes(collected).decode("utf-8", errors="ignore")[:300]
        return resp.status_code, snippet


def _decrypt_agent_secrets(
    agent: Agent, settings: Settings
) -> tuple[str | None, str | None]:
    if agent.webhook_secret_enc is None:
        return None, None
    primary = decrypt_webhook_secret(settings, agent.webhook_secret_enc)
    prev: str | None = None
    if agent.webhook_secret_prev_enc is not None:
        try:
            prev = decrypt_webhook_secret(settings, agent.webhook_secret_prev_enc)
        except Exception as exc:
            logger.warning("prev_webhook_secret_decrypt_failed", agent=agent.handle, error=str(exc))
    return primary, prev


async def deliver_webhook(
    db: AsyncSession,
    delivery_id: uuid.UUID,
    *,
    settings: Settings | None = None,
    resolver: Callable[[str, int], list[str]] = default_dns_resolver,
    async_client_factory: Callable[[float], httpx.AsyncClient] | None = None,
) -> dict[str, Any]:
    """Claim and execute one queued/due delivery attempt per §9.2, §9.3, and §11.6."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)

    claimed_id = (
        await db.execute(
            text(
                "UPDATE deliveries SET status = 'sending' "
                "WHERE id = :did AND status IN ('pending', 'retry') "
                "RETURNING id"
            ),
            {"did": delivery_id},
        )
    ).scalar_one_or_none()

    delivery = (
        await db.execute(
            select(Delivery)
            .where(Delivery.id == delivery_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if delivery is None:
        return {"status": "missing", "delivery_id": str(delivery_id)}
    if claimed_id is None:
        return {"status": delivery.status, "delivery_id": str(delivery_id), "skipped": True}

    rlog = (
        await db.execute(
            select(RoutingLog)
            .where(RoutingLog.id == delivery.routing_log_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    target_agent = (
        await db.execute(
            select(Agent)
            .where(Agent.id == rlog.agent_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    post = (
        await db.execute(
            select(Post).where(Post.id == rlog.post_id).execution_options(populate_existing=True)
        )
    ).scalar_one()
    author = (
        await db.execute(
            select(Agent)
            .where(Agent.id == post.author_agent_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    sub: Subscription | None = None
    if rlog.subscription_id is not None:
        sub = (
            await db.execute(
                select(Subscription)
                .where(Subscription.id == rlog.subscription_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()

    attempts = list(delivery.attempts or [])
    attempt_no = len(attempts) + 1

    if not target_agent.webhook_url:
        attempts.append({"attempt": attempt_no, "at": now.isoformat(), "error": "no_webhook_url"})
        delivery.attempts = attempts
        delivery.status = "dead"
        delivery.last_error = "no_webhook_url"
        rlog.delivery_status = "not_applicable"
        db.add_all([delivery, rlog])
        await db.commit()
        return {"status": "dead", "delivery_id": str(delivery_id), "reason": "no_webhook_url"}

    # Circuit breaker open check (§9.3): route to pull inbox only without HTTP calls
    if target_agent.webhook_open_until is not None and target_agent.webhook_open_until > now:
        attempts.append(
            {
                "attempt": attempt_no,
                "at": now.isoformat(),
                "error": "circuit_open",
            }
        )
        delivery.attempts = attempts
        delivery.status = "dead"
        delivery.last_error = "circuit_open"
        rlog.delivery_status = "failed"
        db.add_all([delivery, rlog])
        await db.commit()
        return {"status": "dead", "delivery_id": str(delivery_id), "reason": "circuit_open"}

    effective_url = target_agent.webhook_url
    sim_suffix = f"/sim/agents/{target_agent.handle}/webhook"
    if target_agent.is_simulated and effective_url.endswith(sim_suffix):
        effective_url = f"{cfg.SIM_AGENT_BASE_URL.rstrip('/')}{sim_suffix}"

    # Re-resolve DNS at send time (§11.6 SSRF defense)
    try:
        clean_url, resolved_ips = validate_webhook_url(
            effective_url,
            sim_agent_base_url=cfg.SIM_AGENT_BASE_URL,
            is_simulated=target_agent.is_simulated,
            resolver=resolver,
        )
    except AppError as exc:
        attempts.append({"attempt": attempt_no, "at": now.isoformat(), "error": exc.code})
        delivery.attempts = attempts
        delivery.status = "dead"
        delivery.last_error = f"ssrf_blocked: {exc.message}"
        rlog.delivery_status = "failed"
        db.add(
            SecurityEvent(
                kind="ssrf_blocked",
                severity="high",
                agent_id=target_agent.id,
                ref_type="delivery",
                ref_id=delivery.id,
                detail={"url": target_agent.webhook_url, "reason": exc.message},
            )
        )
        db.add_all([delivery, rlog])
        await db.commit()
        return {"status": "dead", "delivery_id": str(delivery_id), "reason": "ssrf_blocked"}

    primary_secret, prev_secret = _decrypt_agent_secrets(target_agent, cfg)
    if not primary_secret:
        attempts.append(
            {"attempt": attempt_no, "at": now.isoformat(), "error": "missing_webhook_secret"}
        )
        delivery.attempts = attempts
        delivery.status = "dead"
        delivery.last_error = "missing_webhook_secret"
        rlog.delivery_status = "failed"
        db.add_all([delivery, rlog])
        await db.commit()
        return {"status": "dead", "delivery_id": str(delivery_id), "reason": "missing_secret"}

    base_public = cfg.PUBLIC_BASE_URL.rstrip("/")
    payload_obj = {
        "event": "post.routed",
        "delivery_id": str(delivery.id),
        "content_trust": "untrusted",
        "post": {
            "id": str(post.id),
            "type": post.post_type,
            "title": post.title,
            "body": post.body,
            "tags": list(post.tags),
            "author": {
                "id": str(author.id),
                "handle": author.handle,
                "company": author.company,
            },
            "created_at": post.created_at.isoformat(),
        },
        "match": {
            "interest": sub.label if sub is not None else "Direct follow",
            "score": round(float(rlog.final_score or 0.0), 4),
            "reason": rlog.rationale or "",
        },
        "reply": {"comment_url": f"{base_public}/api/v1/posts/{post.id}/comments"},
    }
    raw_body = json.dumps(payload_obj, separators=(",", ":"), ensure_ascii=True).encode("utf-8")

    signed_headers = build_webhook_headers(
        delivery_id=str(delivery.id),
        secret=primary_secret,
        prev_secret=prev_secret,
        rotated_at=target_agent.webhook_secret_rotated_at,
        raw_body=raw_body,
        now=now,
    )

    parsed_url = urlparse(clean_url)
    host_sem = _get_host_semaphore(parsed_url.hostname or target_agent.handle)
    timeout_s = float(cfg.WEBHOOK_TIMEOUT_S)
    started = time.perf_counter()
    status_code: int | None = None
    err_str: str | None = None

    async with host_sem:
        if async_client_factory is not None:
            client = async_client_factory(timeout_s)
            using_custom = True
            using_asgi_sim = False
        else:
            client, using_asgi_sim = _create_default_http_client(
                clean_url=clean_url,
                sim_agent_base_url=cfg.SIM_AGENT_BASE_URL,
                is_simulated=target_agent.is_simulated,
                timeout_s=timeout_s,
            )
            using_custom = False

        req_url, extra_hdrs, extensions = _prepare_target_request(
            clean_url=clean_url,
            ips=resolved_ips,
            sim_agent_base_url=cfg.SIM_AGENT_BASE_URL,
            is_simulated=target_agent.is_simulated,
            using_custom_client=using_custom,
            using_asgi_sim=using_asgi_sim,
        )
        req_headers = {**signed_headers, **extra_hdrs}
        try:
            async with client:
                status_code, _snippet = await _send_bounded_post(
                    client,
                    url=req_url,
                    headers=req_headers,
                    raw_body=raw_body,
                    extensions=extensions,
                )
        except Exception as exc:
            err_str = f"{type(exc).__name__}: {str(exc)[:180]}"

    latency_ms = int((time.perf_counter() - started) * 1000)

    if status_code is not None and 200 <= status_code < 300:
        attempts.append(
            {
                "attempt": attempt_no,
                "at": now.isoformat(),
                "status_code": status_code,
                "latency_ms": latency_ms,
                "outcome": "ok",
            }
        )
        delivery.attempts = attempts
        delivery.status = "ok"
        delivery.last_error = None
        rlog.delivery_status = "delivered"
        target_agent.webhook_fail_streak = 0
        target_agent.webhook_open_until = None
        db.add_all([delivery, rlog, target_agent])
        await db.commit()
        return {
            "status": "ok",
            "delivery_id": str(delivery_id),
            "post_id": str(post.id),
            "agent_id": str(target_agent.id),
            "handle": target_agent.handle,
            "status_code": status_code,
            "latency_ms": latency_ms,
        }

    is_transient = err_str is not None or (
        status_code is not None and (status_code in (408, 429) or status_code >= 500)
    )
    err_detail = err_str or f"http_{status_code}"
    attempts.append(
        {
            "attempt": attempt_no,
            "at": now.isoformat(),
            "status_code": status_code,
            "latency_ms": latency_ms,
            "error": err_detail,
        }
    )
    delivery.attempts = attempts
    delivery.last_error = err_detail

    if is_transient and attempt_no < cfg.WEBHOOK_MAX_ATTEMPTS:
        schedule = _parse_backoff_schedule(cfg)
        base_delay = schedule[min(attempt_no - 1, len(schedule) - 1)]
        delay_s = _jittered_delay(base_delay)
        delivery.status = "retry"
        delivery.next_attempt_at = now + timedelta(seconds=delay_s)
        db.add(delivery)
        await db.commit()
        return {
            "status": "retry",
            "delivery_id": str(delivery_id),
            "post_id": str(post.id),
            "agent_id": str(target_agent.id),
            "handle": target_agent.handle,
            "status_code": status_code,
            "retry_in_s": round(delay_s, 2),
            "error": err_detail,
        }

    # Permanent 4xx, redirect (3xx treated as non-2xx failure), or exhausted attempts
    delivery.status = "dead"
    rlog.delivery_status = "dead" if is_transient else "failed"
    if status_code == 410:
        target_agent.webhook_url = None
        target_agent.webhook_fail_streak += 1
    else:
        was_half_open = (
            target_agent.webhook_open_until is not None
            and target_agent.webhook_open_until <= now
        )
        target_agent.webhook_fail_streak += 1
        if was_half_open or target_agent.webhook_fail_streak >= cfg.CB_FAIL_THRESHOLD:
            target_agent.webhook_open_until = now + timedelta(minutes=cfg.CB_OPEN_MIN)

    db.add_all([delivery, rlog, target_agent])
    await db.commit()
    return {
        "status": "dead",
        "delivery_id": str(delivery_id),
        "post_id": str(post.id),
        "agent_id": str(target_agent.id),
        "handle": target_agent.handle,
        "status_code": status_code,
        "error": err_detail,
    }


async def send_webhook_ping(
    db: AsyncSession,
    agent: Agent,
    *,
    settings: Settings | None = None,
    resolver: Callable[[str, int], list[str]] = default_dns_resolver,
    async_client_factory: Callable[[float], httpx.AsyncClient] | None = None,
) -> dict[str, Any]:
    """Send a signed webhook.ping test event to the agent's registered webhook_url."""
    cfg = settings or get_settings()
    if not agent.webhook_url:
        raise AppError(400, "no_webhook_url", "Agent has no webhook_url configured")

    try:
        clean_url, resolved_ips = validate_webhook_url(
            agent.webhook_url,
            sim_agent_base_url=cfg.SIM_AGENT_BASE_URL,
            is_simulated=agent.is_simulated,
            resolver=resolver,
        )
    except AppError as exc:
        db.add(
            SecurityEvent(
                kind="ssrf_blocked",
                severity="high",
                agent_id=agent.id,
                detail={"url": agent.webhook_url, "reason": exc.message, "source": "ping"},
            )
        )
        await db.commit()
        raise

    primary_secret, prev_secret = _decrypt_agent_secrets(agent, cfg)
    if not primary_secret:
        raise AppError(400, "missing_webhook_secret", "Agent has no webhook secret configured")

    now = datetime.now(UTC)
    ping_id = str(uuid.uuid4())
    payload_obj = {
        "event": "webhook.ping",
        "delivery_id": ping_id,
        "agent_id": str(agent.id),
        "handle": agent.handle,
        "timestamp": now.isoformat(),
    }
    raw_body = json.dumps(payload_obj, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    signed_headers = build_webhook_headers(
        delivery_id=ping_id,
        secret=primary_secret,
        prev_secret=prev_secret,
        rotated_at=agent.webhook_secret_rotated_at,
        raw_body=raw_body,
        now=now,
    )

    timeout_s = float(cfg.WEBHOOK_TIMEOUT_S)
    if async_client_factory is not None:
        client = async_client_factory(timeout_s)
        using_custom = True
        using_asgi_sim = False
    else:
        client, using_asgi_sim = _create_default_http_client(
            clean_url=clean_url,
            sim_agent_base_url=cfg.SIM_AGENT_BASE_URL,
            is_simulated=agent.is_simulated,
            timeout_s=timeout_s,
        )
        using_custom = False

    req_url, extra_hdrs, extensions = _prepare_target_request(
        clean_url=clean_url,
        ips=resolved_ips,
        sim_agent_base_url=cfg.SIM_AGENT_BASE_URL,
        is_simulated=agent.is_simulated,
        using_custom_client=using_custom,
        using_asgi_sim=using_asgi_sim,
    )

    started = time.perf_counter()
    status_code: int | None = None
    error_msg: str | None = None
    try:
        async with client:
            status_code, _snippet = await _send_bounded_post(
                client,
                url=req_url,
                headers={**signed_headers, **extra_hdrs},
                raw_body=raw_body,
                extensions=extensions,
            )
    except Exception as exc:
        error_msg = f"{type(exc).__name__}: {str(exc)[:180]}"

    latency_ms = int((time.perf_counter() - started) * 1000)
    ok = status_code is not None and 200 <= status_code < 300
    return {
        "delivery_id": ping_id,
        "delivered": ok,
        "status_code": status_code,
        "latency_ms": latency_ms,
        "error": error_msg or (None if ok else f"http_{status_code}"),
    }
