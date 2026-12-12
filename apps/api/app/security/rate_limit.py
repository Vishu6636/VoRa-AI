"""Redis fixed-window rate limiter with automatic in-memory fallback and IP auth lockout."""

from __future__ import annotations

import math
import time
from collections import defaultdict
from dataclasses import dataclass

import redis.asyncio as redis_async
import structlog

from app.core.config import Settings
from app.security.errors import AppError

logger = structlog.get_logger(__name__)

# 80% of Upstash free 500K commands/month hard limit
_REDIS_COMMAND_BUDGET_WARN = 400_000


@dataclass(frozen=True)
class RateLimitResult:
    """Outcome of a single rate-limit evaluation."""

    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int
    backend: str


class RateLimiter:
    """Rate limiter supporting Upstash Redis and process-local memory fallback."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._redis: redis_async.Redis | None = None
        self._commands_used_estimate: int = 0
        self._mem_buckets: dict[str, tuple[int, float]] = {}
        self._mem_lockouts: dict[str, float] = {}
        self._mem_failures: dict[str, list[float]] = defaultdict(list)

    @property
    def commands_used_estimate(self) -> int:
        """Return estimated Redis commands consumed by this process."""
        return self._commands_used_estimate

    def increment_command_estimate(self, count: int = 1) -> None:
        """Record Redis commands consumed elsewhere (streams, nonces)."""
        self._commands_used_estimate += count

    def _can_use_redis(self) -> bool:
        if self._commands_used_estimate >= _REDIS_COMMAND_BUDGET_WARN:
            return False
        url = self._settings.REDIS_URL.strip()
        if not url or "example.upstash.io" in url:
            return False
        if self._settings.ENV == "test":
            return False
        return self._settings.QUEUE_BACKEND == "redis"

    def _get_redis(self) -> redis_async.Redis:
        if self._redis is None:
            self._redis = redis_async.Redis.from_url(
                self._settings.REDIS_URL,
                decode_responses=True,
                socket_timeout=2,
                socket_connect_timeout=2,
            )
        return self._redis

    async def close(self) -> None:
        """Close underlying Redis pool on app shutdown."""
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    def _memory_check(self, key: str, limit: int, window_s: int) -> RateLimitResult:
        now = time.time()
        bucket = int(now // window_s)
        reset_at = (bucket + 1) * window_s
        bucket_key = f"{key}:{bucket}"
        count, exp = self._mem_buckets.get(bucket_key, (0, float(reset_at)))
        if now >= exp:
            count = 0
            exp = float(reset_at)
        count += 1
        self._mem_buckets[bucket_key] = (count, exp)

        # Opportunistically prune stale buckets to keep memory bounded
        if len(self._mem_buckets) > 4096:
            stale = [k for k, (_, t) in self._mem_buckets.items() if t <= now]
            for k in stale:
                self._mem_buckets.pop(k, None)

        allowed = count <= limit
        remaining = max(0, limit - count)
        reset_seconds = max(1, math.ceil(exp - now))
        return RateLimitResult(
            allowed=allowed,
            limit=limit,
            remaining=remaining,
            reset_seconds=reset_seconds,
            backend="memory",
        )

    async def check(
        self,
        *,
        route_class: str,
        subject: str,
        limit: int,
        window_s: int,
        force_memory: bool = False,
    ) -> RateLimitResult:
        """Increment and evaluate a fixed-window counter."""
        key = f"vora:rl:{route_class}:{subject}"
        if force_memory or not self._can_use_redis():
            return self._memory_check(key, limit, window_s)

        now = time.time()
        bucket = int(now // window_s)
        redis_key = f"{key}:{bucket}"
        reset_seconds = max(1, math.ceil(((bucket + 1) * window_s) - now))
        try:
            client = self._get_redis()
            count = int(await client.incr(redis_key))
            self._commands_used_estimate += 1
            if count == 1:
                await client.expire(redis_key, window_s + 5)
                self._commands_used_estimate += 1
            return RateLimitResult(
                allowed=count <= limit,
                limit=limit,
                remaining=max(0, limit - count),
                reset_seconds=reset_seconds,
                backend="redis",
            )
        except Exception as exc:
            logger.warning("rate_limit_redis_fallback", error_type=type(exc).__name__)
            return self._memory_check(key, limit, window_s)

    async def enforce(
        self,
        *,
        route_class: str,
        subject: str,
        limit: int,
        window_s: int,
        force_memory: bool = False,
    ) -> dict[str, str]:
        """Enforce rate limit, returning headers or raising 429 AppError."""
        res = await self.check(
            route_class=route_class,
            subject=subject,
            limit=limit,
            window_s=window_s,
            force_memory=force_memory,
        )
        headers = {
            "RateLimit-Limit": str(res.limit),
            "RateLimit-Remaining": str(res.remaining),
            "RateLimit-Reset": str(res.reset_seconds),
        }
        if not res.allowed:
            headers["Retry-After"] = str(res.reset_seconds)
            raise AppError(
                429,
                "rate_limited",
                f"Rate limit exceeded for {route_class}",
                details={"limit": res.limit, "reset_seconds": res.reset_seconds},
                headers=headers,
            )
        return headers

    async def is_auth_locked(self, ip_hash: str) -> int:
        """Return remaining lockout seconds if IP is locked out from auth failures."""
        now = time.time()
        if self._can_use_redis():
            try:
                client = self._get_redis()
                ttl = int(await client.ttl(f"vora:authlock:{ip_hash}"))
                self._commands_used_estimate += 1
                if ttl > 0:
                    return ttl
            except Exception as exc:
                logger.warning("auth_lock_redis_fallback", error_type=type(exc).__name__)

        exp = self._mem_lockouts.get(ip_hash, 0.0)
        if exp > now:
            return max(1, math.ceil(exp - now))
        self._mem_lockouts.pop(ip_hash, None)
        return 0

    async def record_auth_failure(self, ip_hash: str) -> int | None:
        """Record a failed auth attempt; return lockout seconds if threshold (10/min) reached."""
        if self._can_use_redis():
            try:
                client = self._get_redis()
                fail_key = f"vora:authfail:{ip_hash}:{int(time.time() // 60)}"
                count = int(await client.incr(fail_key))
                self._commands_used_estimate += 1
                if count == 1:
                    await client.expire(fail_key, 65)
                    self._commands_used_estimate += 1
                if count >= 10:
                    lockout_s = 15 * 60
                    await client.set(f"vora:authlock:{ip_hash}", "1", ex=lockout_s)
                    self._commands_used_estimate += 1
                    return lockout_s
                return None
            except Exception as exc:
                logger.warning("auth_fail_redis_fallback", error_type=type(exc).__name__)

        now = time.time()
        window_start = now - 60.0
        entries = [t for t in self._mem_failures[ip_hash] if t >= window_start]
        entries.append(now)
        self._mem_failures[ip_hash] = entries
        if len(entries) >= 10:
            lockout_s = 15 * 60
            self._mem_lockouts[ip_hash] = now + lockout_s
            return lockout_s
        return None
