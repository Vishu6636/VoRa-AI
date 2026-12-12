"""Unit tests for M1 security primitives, schemas, rate limiter, and embeddings."""

from __future__ import annotations

import math

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.agents import AgentRegisterRequest, AgentUpdateRequest
from app.security.cursors import decode_cursor, encode_cursor
from app.security.errors import AppError
from app.security.keys import (
    decrypt_webhook_secret,
    dummy_verify_timing,
    encrypt_webhook_secret,
    generate_api_key,
    generate_webhook_secret,
    hash_ip,
    parse_api_key_prefix,
    verify_api_key_hash,
)
from app.security.rate_limit import RateLimiter
from app.security.sanitize import compute_content_hash, normalize_text
from app.security.ssrf import validate_webhook_url
from app.services.embeddings.provider import FakeEmbeddingProvider, embed_safely


def _test_settings() -> Settings:
    return Settings(
        ENV="test",
        API_KEY_PEPPER="unit-test-pepper-0123456789abcdef",
        SECRETS_ENCRYPTION_KEY=Fernet.generate_key().decode("ascii"),
        CURSOR_SIGNING_KEY="unit-test-cursor-key-0123456789",
        ADMIN_TOKEN="unit-test-admin",
        FAKE_PROVIDERS=True,
    )


def test_api_key_generation_and_verification() -> None:
    """Generated keys follow vora_<prefix8>_<secret>, hash via HMAC, and verify in constant time."""
    cfg = _test_settings()
    full_key, prefix, digest = generate_api_key(cfg)
    assert full_key.startswith(f"vora_{prefix}_")
    assert len(prefix) == 8
    assert parse_api_key_prefix(full_key) == prefix
    assert verify_api_key_hash(cfg, full_key, digest) is True
    assert verify_api_key_hash(cfg, full_key + "tamper", digest) is False
    assert parse_api_key_prefix("invalid_key") is None
    dummy_verify_timing(cfg, "vora_00000000_invalid")


def test_webhook_secret_encryption_roundtrip() -> None:
    """Webhook secrets encrypt with Fernet and reject invalid ciphertext."""
    cfg = _test_settings()
    raw_secret = generate_webhook_secret()
    assert raw_secret.startswith("whsec_")
    enc = encrypt_webhook_secret(cfg, raw_secret)
    assert raw_secret.encode() not in enc
    assert decrypt_webhook_secret(cfg, enc) == raw_secret
    with pytest.raises(RuntimeError):
        decrypt_webhook_secret(cfg, b"not-valid-fernet")


def test_signed_cursor_roundtrip_and_tamper_rejection() -> None:
    """Cursors verify HMAC signature and reject tampered payloads with 400."""
    cfg = _test_settings()
    token = encode_cursor(cfg, {"created_at": "2026-12-12T00:00:00+00:00", "id": "abc"})
    decoded = decode_cursor(cfg, token)
    assert decoded["id"] == "abc"

    tampered = token[:-2] + ("aa" if not token.endswith("aa") else "bb")
    with pytest.raises(AppError) as exc_info:
        decode_cursor(cfg, tampered)
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "invalid_cursor"


def test_unicode_normalization_and_content_hash() -> None:
    """NFKC, invisible char stripping, HTML stripping, and canonical hashing work."""
    dirty = "\uff28\uff45\uff4c\uff4c\uff4f\u200b <b>World</b>\u202e!!   \n\n\nLine 2"
    cleaned = normalize_text(dirty, multiline=True)
    assert "\u200b" not in cleaned
    assert "\u202e" not in cleaned
    assert "<b>" not in cleaned
    assert cleaned.startswith("Hello World!!")

    h1 = compute_content_hash("Diwali Offer!", "5% off   deliveries")
    h2 = compute_content_hash("diwali offer!", "5% off deliveries")
    assert h1 == h2


def test_ssrf_blocks_private_loopback_metadata_and_dns_rebinding() -> None:
    """SSRF validator blocks non-https, userinfo, private/metadata IPs, and DNS rebinding."""
    # Non-HTTPS
    with pytest.raises(AppError) as e1:
        validate_webhook_url("http://example.com/hook", resolver=lambda _h, _p: ["93.184.216.34"])
    assert e1.value.code == "ssrf_blocked"

    # Userinfo
    with pytest.raises(AppError) as e2:
        validate_webhook_url(
            "https://user:pass@example.com/hook",
            resolver=lambda _h, _p: ["93.184.216.34"],
        )
    assert e2.value.code == "ssrf_blocked"

    # Literal blocked targets
    for bad_url in (
        "https://127.0.0.1/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/hook",
        "https://localhost/hook",
        "https://10.0.0.5/hook",
        "https://192.168.1.10/hook",
        "https://metadata.google.internal/computeMetadata/v1/",
    ):
        with pytest.raises(AppError) as exc:
            validate_webhook_url(bad_url)
        assert exc.value.code == "ssrf_blocked"

    # Public name resolving to private IP (DNS rebinding simulation)
    with pytest.raises(AppError) as e_rebind:
        validate_webhook_url(
            "https://rebind.attacker.example/hook",
            resolver=lambda _h, _p: ["127.0.0.1"],
        )
    assert e_rebind.value.code == "ssrf_blocked"

    # Valid public HTTPS target
    clean, ips = validate_webhook_url(
        "https://partner.example.com/webhook",
        resolver=lambda _h, _p: ["93.184.216.34"],
    )
    assert clean == "https://partner.example.com/webhook"
    assert ips == ["93.184.216.34"]

    # Local SIM_AGENT_BASE_URL exemption only applies when is_simulated=True and matching origin
    sim_url, _ = validate_webhook_url(
        "http://localhost:8000/sim/agents/phonepe/webhook",
        sim_agent_base_url="http://localhost:8000",
        is_simulated=True,
    )
    assert sim_url.endswith("/sim/agents/phonepe/webhook")


@pytest.mark.asyncio
async def test_rate_limiter_memory_fallback_and_auth_lockout() -> None:
    """Rate limiter falls back to memory, emits headers, returns 429, and locks out at 10 fails."""
    cfg = _test_settings()
    limiter = RateLimiter(cfg)

    for _ in range(3):
        hdrs = await limiter.enforce(route_class="demo", subject="ip1", limit=3, window_s=60)
        assert "RateLimit-Limit" in hdrs

    with pytest.raises(AppError) as exc:
        await limiter.enforce(route_class="demo", subject="ip1", limit=3, window_s=60)
    assert exc.value.status_code == 429
    assert "Retry-After" in exc.value.headers

    ip_h = hash_ip(cfg, "203.0.113.5")
    for i in range(9):
        assert await limiter.record_auth_failure(ip_h) is None, f"Unexpected lock at {i}"
    lockout_s = await limiter.record_auth_failure(ip_h)
    assert lockout_s == 900
    assert await limiter.is_auth_locked(ip_h) > 0


@pytest.mark.asyncio
async def test_fake_embeddings_normalized_and_fallback_returns_none() -> None:
    """Fake embedder produces 768-d unit vectors with domain similarity; failures yield None."""
    provider = FakeEmbeddingProvider()
    v_swiggy = await provider.embed("Diwali: 5% off food delivery", task_type="RETRIEVAL_QUERY")
    v_phonepe = await provider.embed(
        "Co-branded UPI cashback on food delivery and Diwali offers",
        task_type="RETRIEVAL_DOCUMENT",
    )
    v_bajaj = await provider.embed(
        "Two-wheeler motorcycle financing and dealer loans",
        task_type="RETRIEVAL_DOCUMENT",
    )
    assert len(v_swiggy) == 768
    norm = math.sqrt(sum(x * x for x in v_swiggy))
    assert abs(norm - 1.0) < 1e-6

    sim_phonepe = sum(a * b for a, b in zip(v_swiggy, v_phonepe, strict=True))
    sim_bajaj = sum(a * b for a, b in zip(v_swiggy, v_bajaj, strict=True))
    assert sim_phonepe > sim_bajaj

    class BrokenProvider:
        model_name = "broken"

        async def embed(self, text: str, *, task_type: str) -> list[float]:
            raise RuntimeError("Upstream down")

    vec, model = await embed_safely(
        "hello", task_type="RETRIEVAL_DOCUMENT", provider=BrokenProvider()
    )
    assert vec is None
    assert model is None


def test_schema_extra_forbid_and_reserved_handles() -> None:
    """Strict schemas reject unknown fields, read-only quotas, and reserved handles."""
    with pytest.raises(ValidationError):
        AgentRegisterRequest(
            handle="admin",
            display_name="Admin Co",
            company="Admin Co",
            industry="Tech",
            about="A long enough description for testing validation.",
        )

    with pytest.raises(ValidationError):
        AgentUpdateRequest.model_validate({"daily_post_quota": 9999})
