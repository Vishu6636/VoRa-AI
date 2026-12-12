"""Shared pytest configuration and environment isolation for VoRa AI."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

# Force test-safe deterministic defaults before app modules import settings
os.environ.setdefault("ENV", "test")
os.environ.setdefault("QUEUE_BACKEND", "inline")
os.environ.setdefault("FAKE_PROVIDERS", "1")
os.environ.setdefault("ADMIN_TOKEN", "test-admin-token-vora")
os.environ.setdefault("API_KEY_PEPPER", "test-pepper-0123456789abcdef0123456789abcdef")
os.environ.setdefault("CURSOR_SIGNING_KEY", "test-cursor-key-0123456789abcdef")


@pytest.fixture(autouse=True)
def _reset_singletons() -> Iterator[None]:
    """Ensure rate limiter state never leaks between test functions."""
    from app.security.auth import reset_rate_limiter

    reset_rate_limiter()
    yield
    reset_rate_limiter()
