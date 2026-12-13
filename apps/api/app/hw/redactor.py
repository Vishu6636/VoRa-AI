"""Privacy redaction scrubbing PII/identifiers before cloud LLM calls (§13.7)."""

from __future__ import annotations

import re
from typing import Any

_MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}[:\-]){5}[0-9a-fA-F]{2}\b")
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_USER_PATH_RE = re.compile(r"(/(?:home|Users)/)[A-Za-z0-9._-]+")
_SENSITIVE_KEYS = frozenset(
    {"serial", "serial_number", "uuid", "mac", "hostname", "user", "username"}
)


def redact_text(text: str) -> str:
    """Scrub MAC addresses, UUIDs, IPs, and user home usernames from strings."""
    cleaned = _MAC_RE.sub("<redacted-mac>", text)
    cleaned = _UUID_RE.sub("<redacted-uuid>", cleaned)
    cleaned = _IPV4_RE.sub("<redacted-ip>", cleaned)
    cleaned = _USER_PATH_RE.sub(r"\1<redacted-user>", cleaned)
    return cleaned


def redact_for_cloud(payload: Any) -> Any:
    """Recursively sanitize tool JSON before transmitting to external cloud LLM APIs."""
    if isinstance(payload, dict):
        out: dict[str, Any] = {}
        for k, v in payload.items():
            if k.lower() in _SENSITIVE_KEYS:
                out[k] = "<redacted>"
            else:
                out[k] = redact_for_cloud(v)
        return out
    if isinstance(payload, list):
        return [redact_for_cloud(item) for item in payload]
    if isinstance(payload, str):
        return redact_text(payload)
    return payload
