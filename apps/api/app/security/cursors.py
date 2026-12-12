"""Opaque HMAC-signed cursor pagination helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

from app.core.config import Settings
from app.security.errors import AppError


def _cursor_key(settings: Settings) -> bytes:
    raw = settings.CURSOR_SIGNING_KEY.strip()
    if not raw:
        if settings.ENV == "production":
            raise RuntimeError("CURSOR_SIGNING_KEY must be configured in production")
        raw = "vora-dev-cursor-signing-key"
    return raw.encode("utf-8")


def encode_cursor(settings: Settings, payload: dict[str, Any]) -> str:
    """Serialize and HMAC-sign a pagination cursor."""
    raw_json = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")
    sig = hmac.new(_cursor_key(settings), b64.encode("ascii"), hashlib.sha256).hexdigest()[:32]
    return f"{b64}.{sig}"


def decode_cursor(settings: Settings, token: str) -> dict[str, Any]:
    """Verify HMAC signature and decode a pagination cursor."""
    if not token or "." not in token:
        raise AppError(400, "invalid_cursor", "Malformed pagination cursor")
    b64, sig = token.rsplit(".", 1)
    expected = hmac.new(_cursor_key(settings), b64.encode("ascii"), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        raise AppError(400, "invalid_cursor", "Invalid pagination cursor signature")

    pad = "=" * (-len(b64) % 4)
    try:
        decoded = base64.urlsafe_b64decode(b64 + pad)
        data = json.loads(decoded.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Cursor payload must be an object")
        return data
    except Exception as exc:
        raise AppError(400, "invalid_cursor", "Corrupted pagination cursor") from exc
