"""HMAC-SHA256 webhook signing and replay-protected reference verifier (§9.2 / S2)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from app.core.config import Settings, get_settings

logger = structlog.get_logger(__name__)

_HEADER_DELIVERY_ID = "X-VoRa-Delivery-Id"
_HEADER_TIMESTAMP = "X-VoRa-Timestamp"
_HEADER_NONCE = "X-VoRa-Nonce"
_HEADER_SIGNATURE = "X-VoRa-Signature"
_GRACE_WINDOW = timedelta(hours=24)


class WebhookVerificationError(Exception):
    """Raised when an incoming webhook fails signature, freshness, or replay checks."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class WebhookVerificationResult:
    """Verified webhook delivery metadata."""

    delivery_id: str
    timestamp: int
    nonce: str
    used_previous_secret: bool


def compute_sha256_hex(raw_body: bytes) -> str:
    """Compute lowercase SHA-256 hex digest of raw webhook bytes."""
    return hashlib.sha256(raw_body).hexdigest()


def build_signing_string(
    *,
    timestamp: str | int,
    nonce: str,
    delivery_id: str,
    body_sha256_hex: str,
) -> str:
    """Build canonical signing string: v1:{ts}:{nonce}:{delivery_id}:{sha256_hex}."""
    return f"v1:{timestamp}:{nonce}:{delivery_id}:{body_sha256_hex}"


def sign_payload(
    *,
    secret: str,
    timestamp: str | int,
    nonce: str,
    delivery_id: str,
    raw_body: bytes,
) -> str:
    """Return hex HMAC-SHA256 signature for a webhook payload."""
    body_hash = compute_sha256_hex(raw_body)
    msg = build_signing_string(
        timestamp=timestamp,
        nonce=nonce,
        delivery_id=delivery_id,
        body_sha256_hex=body_hash,
    ).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def build_webhook_headers(
    *,
    delivery_id: str,
    secret: str,
    raw_body: bytes,
    prev_secret: str | None = None,
    rotated_at: datetime | None = None,
    timestamp: int | None = None,
    nonce: str | None = None,
    now: datetime | None = None,
) -> dict[str, str]:
    """Construct outbound X-VoRa-* webhook headers including rotation grace signature."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    nonce_val = secrets.token_hex(16) if nonce is None else nonce
    ref_now = now or datetime.now(UTC)

    sig_new = sign_payload(
        secret=secret,
        timestamp=ts,
        nonce=nonce_val,
        delivery_id=delivery_id,
        raw_body=raw_body,
    )
    signatures = [f"v1={sig_new}"]

    if prev_secret:
        in_grace = rotated_at is None or (ref_now - rotated_at) <= _GRACE_WINDOW
        if in_grace:
            sig_old = sign_payload(
                secret=prev_secret,
                timestamp=ts,
                nonce=nonce_val,
                delivery_id=delivery_id,
                raw_body=raw_body,
            )
            if sig_old != sig_new:
                signatures.append(f"v1={sig_old}")

    return {
        "Content-Type": "application/json",
        _HEADER_DELIVERY_ID: delivery_id,
        _HEADER_TIMESTAMP: str(ts),
        _HEADER_NONCE: nonce_val,
        _HEADER_SIGNATURE: ",".join(signatures),
    }


class NonceReplayStore:
    """Replay-prevention store backed by Upstash Redis SET NX EX with memory fallback."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._redis: Any | None = None
        self._lock = asyncio.Lock()
        self._memory: dict[str, float] = {}
        self._max_memory_entries = 10_000

    async def _get_redis(self) -> Any | None:
        if (
            self._settings.FAKE_PROVIDERS
            or not self._settings.REDIS_URL.strip()
            or self._settings.QUEUE_BACKEND != "redis"
        ):
            return None
        if self._redis is None:
            import redis.asyncio as aioredis

            self._redis = aioredis.from_url(  # type: ignore[no-untyped-call]
                self._settings.REDIS_URL.strip(),
                decode_responses=True,
                socket_connect_timeout=3,
                socket_timeout=3,
            )
        return self._redis

    async def close(self) -> None:
        """Close underlying Redis pool if opened."""
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    async def check_and_mark(self, scope: str, nonce: str, ttl_s: int = 600) -> bool:
        """Return True if nonce is fresh and mark it seen; False on replay."""
        client = await self._get_redis()
        redis_key = f"vora:wh_nonce:{scope}:{nonce}"
        if client is not None:
            try:
                was_set = await client.set(redis_key, "1", ex=max(60, ttl_s), nx=True)
                return bool(was_set)
            except Exception as exc:
                logger.warning("nonce_store_redis_fallback", error=str(exc))

        now = time.monotonic()
        async with self._lock:
            expired = [k for k, exp in self._memory.items() if exp <= now]
            for k in expired:
                del self._memory[k]
            if len(self._memory) >= self._max_memory_entries:
                # Evict oldest entries smoothly under memory pressure
                oldest = sorted(self._memory.items(), key=lambda kv: kv[1])[:1000]
                for k, _ in oldest:
                    self._memory.pop(k, None)
            if redis_key in self._memory:
                return False
            self._memory[redis_key] = now + max(60, ttl_s)
            return True


_replay_store: NonceReplayStore | None = None


def get_nonce_replay_store() -> NonceReplayStore:
    """Return shared NonceReplayStore singleton."""
    global _replay_store
    if _replay_store is None:
        _replay_store = NonceReplayStore(get_settings())
    return _replay_store


def reset_nonce_replay_store() -> None:
    """Reset shared NonceReplayStore singleton (for unit tests)."""
    global _replay_store
    _replay_store = None


def _get_header_ci(headers: Mapping[str, str], target: str) -> str | None:
    target_lower = target.lower()
    for k, v in headers.items():
        if k.lower() == target_lower:
            return v
    return None


def _parse_v1_signatures(header_value: str) -> list[str]:
    sigs: list[str] = []
    for part in header_value.split(","):
        piece = part.strip()
        if piece.startswith("v1="):
            hex_val = piece[3:].strip().lower()
            if len(hex_val) == 64:
                sigs.append(hex_val)
    return sigs


async def verify_webhook_request(
    *,
    headers: Mapping[str, str],
    raw_body: bytes,
    secret: str,
    prev_secret: str | None = None,
    rotated_at: datetime | None = None,
    tolerance_s: int = 300,
    replay_scope: str = "default",
    replay_store: NonceReplayStore | None = None,
    now: int | None = None,
) -> WebhookVerificationResult:
    """Verify incoming VoRa webhook headers, HMAC signature, freshness, and nonce replay."""
    delivery_id = (_get_header_ci(headers, _HEADER_DELIVERY_ID) or "").strip()
    ts_raw = (_get_header_ci(headers, _HEADER_TIMESTAMP) or "").strip()
    nonce = (_get_header_ci(headers, _HEADER_NONCE) or "").strip()
    sig_header = (_get_header_ci(headers, _HEADER_SIGNATURE) or "").strip()

    if not delivery_id or not ts_raw or not nonce or not sig_header:
        raise WebhookVerificationError("missing_headers", "Required X-VoRa-* headers missing")

    if len(nonce) < 16 or len(nonce) > 128:
        raise WebhookVerificationError("invalid_nonce", "Invalid webhook nonce format")

    try:
        ts = int(ts_raw)
    except ValueError as exc:
        raise WebhookVerificationError(
            "invalid_timestamp", "Timestamp must be integer seconds"
        ) from exc

    now_ts = int(time.time()) if now is None else int(now)
    if abs(now_ts - ts) > tolerance_s:
        raise WebhookVerificationError(
            "stale_timestamp", "Webhook timestamp outside tolerance window"
        )

    candidate_sigs = _parse_v1_signatures(sig_header)
    if not candidate_sigs:
        raise WebhookVerificationError("invalid_signature_format", "Missing v1= HMAC signature")

    expected_new = sign_payload(
        secret=secret,
        timestamp=ts,
        nonce=nonce,
        delivery_id=delivery_id,
        raw_body=raw_body,
    )
    matched_new = any(hmac.compare_digest(cand, expected_new) for cand in candidate_sigs)

    matched_prev = False
    if not matched_new and prev_secret:
        ref_dt = datetime.fromtimestamp(now_ts, tz=UTC)
        in_grace = rotated_at is None or (ref_dt - rotated_at) <= _GRACE_WINDOW
        if in_grace:
            expected_prev = sign_payload(
                secret=prev_secret,
                timestamp=ts,
                nonce=nonce,
                delivery_id=delivery_id,
                raw_body=raw_body,
            )
            matched_prev = any(hmac.compare_digest(cand, expected_prev) for cand in candidate_sigs)

    if not matched_new and not matched_prev:
        raise WebhookVerificationError("invalid_signature", "Webhook HMAC signature mismatch")

    store = replay_store or get_nonce_replay_store()
    ttl_s = max(600, tolerance_s * 2)
    if not await store.check_and_mark(replay_scope, nonce, ttl_s=ttl_s):
        raise WebhookVerificationError("nonce_replayed", "Webhook nonce was already used")

    return WebhookVerificationResult(
        delivery_id=delivery_id,
        timestamp=ts,
        nonce=nonce,
        used_previous_secret=matched_prev,
    )
