"""Targeted unit & negative security tests closing coverage gates on security/ & hw/parsers.py."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from app.core.config import Settings
from app.hw.parsers import (
    format_bytes_human,
    parse_battery_power,
    parse_cpu_summary,
    parse_filesystem_usage,
    parse_gpu_devices,
    parse_gpu_nvidia,
    parse_network_adapters,
    parse_storage_devices,
    parse_thermal_sensors,
    parse_usb_devices,
)
from app.security.auth import (
    get_client_ip,
    get_rate_limiter,
    require_admin,
    require_agent,
    reset_rate_limiter,
)
from app.security.cursors import decode_cursor, encode_cursor
from app.security.errors import AppError, register_exception_handlers
from app.security.keys import (
    decrypt_webhook_secret,
    derive_sim_agent_key,
    encrypt_webhook_secret,
    generate_api_key,
    hash_ip,
)
from app.security.rate_limit import RateLimiter
from app.security.sanitize import normalize_text
from app.security.ssrf import is_ip_blocked, validate_webhook_url


def _make_request(
    *,
    path: str = "/api/v1/posts",
    xff: str | None = None,
    client_host: str | None = "203.0.113.5",
    request_id: str | None = None,
) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode("latin1")))
    if request_id is not None:
        headers.append((b"x-request-id", request_id.encode("latin1")))
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": headers,
        "client": (client_host, 12345) if client_host is not None else None,
        "query_string": b"",
    }
    return Request(scope)


def test_keys_and_cursors_production_guards_and_malformed_inputs() -> None:
    """Cover production guardrails and error paths in keys.py, cursors.py, sanitize.py."""
    prod_blank = Settings(
        ENV="production",
        API_KEY_PEPPER="",
        SECRETS_ENCRYPTION_KEY="",
        CURSOR_SIGNING_KEY="",
    )
    with pytest.raises(RuntimeError, match="API_KEY_PEPPER"):
        hash_ip(prod_blank, "1.2.3.4")

    with pytest.raises(RuntimeError, match="SECRETS_ENCRYPTION_KEY"):
        encrypt_webhook_secret(prod_blank, "whsec_secret")

    with pytest.raises(RuntimeError, match="CURSOR_SIGNING_KEY"):
        encode_cursor(prod_blank, {"id": "1"})

    dev_cfg = Settings(ENV="test", API_KEY_PEPPER="dev-pep", CURSOR_SIGNING_KEY="cur-key")
    with pytest.raises(RuntimeError, match="Failed to decrypt"):
        decrypt_webhook_secret(dev_cfg, b"not-a-valid-fernet-token")

    # Non-dict JSON payload signed validly
    list_b64 = base64.urlsafe_b64encode(b"[1,2,3]").decode("ascii").rstrip("=")
    sig = hmac.new(b"cur-key", list_b64.encode("ascii"), hashlib.sha256).hexdigest()[:32]
    with pytest.raises(AppError) as exc_info:
        decode_cursor(dev_cfg, f"{list_b64}.{sig}")
    assert exc_info.value.code == "invalid_cursor"

    # Control characters & tab stripping in sanitize.normalize_text
    cleaned = normalize_text("Hello\t\tWorld\x07\x0b\nLine2", multiline=True)
    assert cleaned == "Hello World\nLine2"

    # API key helpers sanity
    key, prefix, digest = generate_api_key(dev_cfg)
    assert key.startswith(f"vora_{prefix}_") and len(digest) == 32
    sim_key, sim_pref, _ = derive_sim_agent_key(dev_cfg, "phonepe")
    assert sim_key.startswith(f"vora_{sim_pref}_")


def test_ssrf_edge_cases_ipv4_mapped_cgnat_and_dns_failures() -> None:
    """Cover IPv4-mapped IPv6, CGNAT 100.64/10, userinfo, and DNS errors."""
    assert is_ip_blocked("not-an-ip") is True
    assert is_ip_blocked("::ffff:127.0.0.1") is True
    assert is_ip_blocked("100.64.10.1") is True
    assert is_ip_blocked("8.8.8.8") is False

    with pytest.raises(AppError) as e_user:
        validate_webhook_url("https://user:pass@example.com/hook")
    assert e_user.value.code == "ssrf_blocked"

    with pytest.raises(AppError) as e_host:
        validate_webhook_url("https:///only-path")
    assert e_host.value.code == "ssrf_blocked"

    with pytest.raises(AppError) as e_dns:
        validate_webhook_url(
            "https://unresolvable.example/hook",
            resolver=lambda _h, _p: (_ for _ in ()).throw(OSError("dns fail")),
        )
    assert e_dns.value.code == "ssrf_blocked"

    with pytest.raises(AppError) as e_empty:
        validate_webhook_url("https://empty.example/hook", resolver=lambda _h, _p: [])
    assert e_empty.value.code == "ssrf_blocked"


@pytest.mark.asyncio
async def test_error_handlers_cover_http_validation_and_500() -> None:
    """Cover handle_validation_error, handle_http_exception, and handle_unexpected_error."""
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/err/{code}")
    async def _err(code: int) -> dict[str, str]:
        raise HTTPException(status_code=code, detail=f"boom-{code}")

    @app.get("/typed/{num}")
    async def _typed(num: int) -> dict[str, int]:
        return {"num": num}

    @app.get("/crash")
    async def _crash() -> dict[str, str]:
        raise RuntimeError("secret-crash-stack")

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for status, expected_code in [
            (401, "unauthorized"),
            (403, "forbidden"),
            (404, "not_found"),
            (405, "method_not_allowed"),
            (418, "http_error"),
        ]:
            res = await client.get(f"/err/{status}", headers={"X-Request-ID": "req-123"})
            assert res.status_code == status
            body = res.json()
            assert body["error"]["code"] == expected_code
            assert body["error"]["request_id"] == "req-123"

        r422 = await client.get("/typed/not-an-int")
        assert r422.status_code == 422
        assert r422.json()["error"]["code"] == "validation_error"

        r500 = await client.get("/crash")
        assert r500.status_code == 500
        assert r500.json()["error"]["code"] == "internal_error"
        assert "secret-crash-stack" not in r500.text


@pytest.mark.asyncio
async def test_rate_limiter_redis_and_memory_fallback_paths() -> None:
    """Cover Redis success, Redis error fallback, bucket pruning, enforce 429, and auth locks."""
    prod_cfg = Settings(
        ENV="production",
        QUEUE_BACKEND="redis",
        REDIS_URL="rediss://default:token@my-real-upstash.upstash.io:6379",
    )
    limiter = RateLimiter(prod_cfg)

    fake_redis = MagicMock()
    fake_redis.incr = AsyncMock(return_value=1)
    fake_redis.expire = AsyncMock(return_value=True)
    fake_redis.set = AsyncMock(return_value=True)
    fake_redis.ttl = AsyncMock(return_value=45)
    fake_redis.aclose = AsyncMock()
    limiter._redis = fake_redis

    res = await limiter.check(route_class="read", subject="ip1", limit=5, window_s=60)
    assert res.backend == "redis" and res.allowed is True
    assert limiter.commands_used_estimate == 2
    assert await limiter.is_auth_locked("ip1") == 45

    fake_redis.incr = AsyncMock(return_value=10)
    assert await limiter.record_auth_failure("ip1") == 900

    # Force Redis failure -> automatic memory fallback
    fake_redis.incr = AsyncMock(side_effect=RuntimeError("redis down"))
    fake_redis.ttl = AsyncMock(side_effect=RuntimeError("redis down"))
    res_fb = await limiter.check(route_class="read", subject="ip2", limit=1, window_s=60)
    assert res_fb.backend == "memory" and res_fb.allowed is True

    with pytest.raises(AppError) as rl_err:
        await limiter.enforce(route_class="read", subject="ip2", limit=1, window_s=60)
    assert rl_err.value.status_code == 429

    # Pre-populate expired bucket + >4096 stale entries to test pruning & expiry cleanup
    limiter._mem_buckets = {f"stale:{i}": (1, time.time() - 5) for i in range(4100)}
    limiter._mem_buckets[f"vora:rl:prune:sub:{int(time.time() // 60)}"] = (9, time.time() - 1)
    pruned = await limiter.check(
        route_class="prune", subject="sub", limit=5, window_s=60, force_memory=True
    )
    assert pruned.allowed is True

    limiter._mem_lockouts["expired-ip"] = time.time() - 10
    assert await limiter.is_auth_locked("expired-ip") == 0

    limiter.increment_command_estimate(400_000)
    assert limiter._can_use_redis() is False
    await limiter.close()


@pytest.mark.asyncio
async def test_auth_dependencies_edge_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cover get_client_ip, require_admin failures, and require_agent branches."""
    assert get_client_ip(_make_request(xff="198.51.100.7, 10.0.0.1")) == "198.51.100.7"
    assert get_client_ip(_make_request(client_host=None)) == "0.0.0.0"  # noqa: S104

    reset_rate_limiter()
    _ = get_rate_limiter()

    # Admin unconfigured / invalid / valid
    monkeypatch.setattr(
        "app.security.auth.get_settings",
        lambda: Settings(ENV="test", ADMIN_TOKEN=""),
    )
    with pytest.raises(AppError) as adm_503:
        await require_admin(_make_request(), x_admin_token="anything")
    assert adm_503.value.status_code == 503

    monkeypatch.setattr(
        "app.security.auth.get_settings",
        lambda: Settings(ENV="test", ADMIN_TOKEN="secret-adm", API_KEY_PEPPER="pep"),
    )
    with pytest.raises(AppError) as adm_401:
        await require_admin(_make_request(), x_admin_token="wrong")
    assert adm_401.value.status_code == 401
    req_ok = _make_request()
    await require_admin(req_ok, x_admin_token="secret-adm")
    assert req_ok.state.is_admin is True

    # require_agent with mock AsyncSession covering missing, malformed, unknown, suspended
    db = MagicMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    scalar_res = MagicMock()
    scalar_res.scalar_one_or_none = MagicMock(return_value=None)
    db.execute = AsyncMock(return_value=scalar_res)

    with pytest.raises(AppError):
        await require_agent(_make_request(), db=db, authorization=None)
    with pytest.raises(AppError):
        await require_agent(_make_request(), db=db, authorization="Bearer bad_key")

    cfg = Settings(ENV="test", API_KEY_PEPPER="pep")
    good_key, good_pref, good_hash = generate_api_key(cfg)
    with pytest.raises(AppError):
        await require_agent(_make_request(), db=db, authorization=f"Bearer {good_key}")

    suspended_agent = SimpleNamespace(
        id=uuid.uuid4(),
        api_key_prefix=good_pref,
        api_key_hash=good_hash,
        status="suspended",
        last_seen_at=None,
    )
    scalar_res.scalar_one_or_none = MagicMock(return_value=suspended_agent)
    with pytest.raises(AppError) as e_susp:
        await require_agent(_make_request(), db=db, authorization=f"Bearer {good_key}")
    assert e_susp.value.status_code == 403

    # Hash mismatch + active success path
    other_key, _, _ = generate_api_key(cfg)
    active_agent = SimpleNamespace(
        id=uuid.uuid4(),
        api_key_prefix=good_pref,
        api_key_hash=good_hash,
        status="active",
        last_seen_at=None,
    )
    scalar_res.scalar_one_or_none = MagicMock(return_value=active_agent)
    with pytest.raises(AppError) as e_hash:
        await require_agent(_make_request(), db=db, authorization=f"Bearer {other_key}")
    assert e_hash.value.status_code == 401

    req_active = _make_request()
    authed = await require_agent(req_active, db=db, authorization=f"Bearer {good_key}")
    assert authed is active_agent
    assert req_active.state.auth_agent_id == active_agent.id


def test_hw_parsers_edge_cases_for_high_coverage() -> None:
    """Exercise remaining parser branches cleanly."""
    assert format_bytes_human(512, binary_preferred=False) == "512 B"
    assert format_bytes_human(2 * (1024**4), binary_preferred=True) == "2 TiB"
    assert format_bytes_human(64 * (1024**2), binary_preferred=True) == "64 MB"

    with pytest.raises(ValueError):
        parse_cpu_summary('{"lscpu": []}')
    with pytest.raises(ValueError):
        parse_cpu_summary("not json or cpuinfo")
    with pytest.raises(ValueError):
        parse_storage_devices("   ")
    with pytest.raises(ValueError):
        parse_filesystem_usage("   ")
    with pytest.raises(ValueError):
        parse_gpu_devices("   ")
    with pytest.raises(ValueError):
        parse_gpu_nvidia("   ")
    with pytest.raises(ValueError):
        parse_gpu_nvidia("RTX 4070, bad_vram")
    with pytest.raises(ValueError):
        parse_battery_power("   ")
    with pytest.raises(ValueError):
        parse_network_adapters("   ")
    with pytest.raises(ValueError):
        parse_usb_devices("   ")
    with pytest.raises(ValueError):
        parse_thermal_sensors("   ")
