"""Walking skeleton tests for VoRa AI system endpoints, CORS, and security headers."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import app


def test_healthz_root_and_v1() -> None:
    """Liveness endpoints respond 200 with VoRa AI identity and nosniff header."""
    client = TestClient(app)
    for path in ("/healthz", "/api/v1/healthz"):
        resp = client.get(path)
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["service"] == "VoRa AI"
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert "x-request-id" in resp.headers


def test_version_endpoint() -> None:
    """Version endpoint reports VoRa AI config version."""
    client = TestClient(app)
    resp = client.get("/api/v1/version")
    assert resp.status_code == 200
    assert resp.json()["service"] == "VoRa AI"
    assert resp.json()["config_version"] == "vora-v0.1"


def test_readyz_degraded_when_db_unreachable() -> None:
    """Readiness probe returns 503 with structured status when DB is down."""
    client = TestClient(app)
    with patch(
        "app.routers.system.check_db_health",
        new=AsyncMock(return_value={"ok": False, "error": "OperationalError"}),
    ):
        resp = client.get("/api/v1/readyz")
    assert resp.status_code == 503
    assert resp.json()["status"] == "degraded"
    assert resp.json()["db"]["ok"] is False


def test_cors_allows_configured_origin_and_blocks_unknown() -> None:
    """CORS echoes allowed origin and omits Allow-Origin for untrusted origin."""
    client = TestClient(app)
    ok_resp = client.get("/healthz", headers={"Origin": "http://localhost:3000"})
    assert ok_resp.headers.get("access-control-allow-origin") == "http://localhost:3000"

    bad_resp = client.get("/healthz", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in bad_resp.headers


def test_auth_header_triggers_no_store_cache_control() -> None:
    """Requests carrying Authorization receive Cache-Control: no-store."""
    client = TestClient(app)
    resp = client.get("/api/v1/version", headers={"Authorization": "Bearer vora_test_123456"})
    assert resp.headers.get("cache-control") == "no-store"


def test_oversized_content_length_returns_413() -> None:
    """Requests exceeding MAX_BODY_BYTES return structured 413 payload."""
    client = TestClient(app)
    resp = client.post(
        "/healthz",
        headers={"Content-Length": "999999"},
    )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "payload_too_large"


def test_log_redaction_preserves_event_names_and_strips_keys() -> None:
    """Secret redaction masks vora_ keys/tokens without hiding event names."""
    from app.core.logging import redact_processor

    event = {
        "event": "vora_api_startup",
        "authorization": "Bearer supersecret",
        "note": "key vora_ab12cd34_secret99999 leaked",
    }
    out = redact_processor(None, "info", event)
    assert out["event"] == "vora_api_startup"
    assert out["authorization"] == "[REDACTED]"
    assert "secret99999" not in str(out["note"])
    assert "[REDACTED]" in str(out["note"])
