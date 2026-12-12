"""API key hashing, webhook secret Fernet encryption, and IP hashing."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings

_ALNUM = "abcdefghijklmnopqrstuvwxyz0123456789"
_KEY_PATTERN = re.compile(r"^vora_([a-z0-9]{8})_([A-Za-z0-9_-]{24,64})$")


def _pepper_bytes(settings: Settings) -> bytes:
    pepper = settings.API_KEY_PEPPER.strip()
    if not pepper:
        if settings.ENV == "production":
            raise RuntimeError("API_KEY_PEPPER must be configured in production")
        pepper = "vora-dev-ephemeral-pepper"
    return pepper.encode("utf-8")


def _fernet_instance(settings: Settings) -> Fernet:
    raw = settings.SECRETS_ENCRYPTION_KEY.strip()
    if not raw:
        if settings.ENV == "production":
            raise RuntimeError("SECRETS_ENCRYPTION_KEY must be configured in production")
        digest = hashlib.sha256(_pepper_bytes(settings)).digest()
        raw = base64.urlsafe_b64encode(digest).decode("ascii")
    return Fernet(raw.encode("ascii"))


def generate_api_key(settings: Settings) -> tuple[str, str, bytes]:
    """Generate (full_key, prefix8, hmac_sha256_digest)."""
    prefix = "".join(secrets.choice(_ALNUM) for _ in range(8))
    secret = secrets.token_urlsafe(24)
    full_key = f"vora_{prefix}_{secret}"
    digest = hash_api_key(settings, full_key)
    return full_key, prefix, digest


def derive_sim_agent_key(settings: Settings, handle: str) -> tuple[str, str, bytes]:
    """Deterministically derive (full_key, prefix8, hmac_hash) for platform-owned sim agents."""
    pepper = _pepper_bytes(settings)
    p_digest = hmac.new(pepper, f"vora-sim-prefix:{handle}".encode(), hashlib.sha256).digest()
    prefix = "".join(_ALNUM[b % len(_ALNUM)] for b in p_digest[:8])
    s_digest = hmac.new(pepper, f"vora-sim-secret:{handle}".encode(), hashlib.sha256).digest()
    secret = base64.urlsafe_b64encode(s_digest).decode("ascii").rstrip("=")
    full_key = f"vora_{prefix}_{secret}"
    return full_key, prefix, hash_api_key(settings, full_key)


def parse_api_key_prefix(full_key: str) -> str | None:
    """Extract the 8-char prefix from a well-formed VoRa API key."""
    match = _KEY_PATTERN.match(full_key.strip())
    return match.group(1) if match else None


def hash_api_key(settings: Settings, full_key: str) -> bytes:
    """Compute HMAC-SHA256(pepper, full_key) digest."""
    return hmac.new(_pepper_bytes(settings), full_key.encode("utf-8"), hashlib.sha256).digest()


def verify_api_key_hash(settings: Settings, full_key: str, expected_hash: bytes) -> bool:
    """Constant-time verification of an API key against stored HMAC digest."""
    candidate = hash_api_key(settings, full_key)
    return hmac.compare_digest(candidate, expected_hash)


def dummy_verify_timing(settings: Settings, full_key: str) -> None:
    """Perform dummy HMAC comparison so missing-prefix lookups match failure timing."""
    candidate = hash_api_key(settings, full_key)
    hmac.compare_digest(candidate, b"\x00" * 32)


def generate_webhook_secret() -> str:
    """Generate a new webhook signing secret."""
    return f"whsec_{secrets.token_urlsafe(32)}"


def encrypt_webhook_secret(settings: Settings, plaintext: str) -> bytes:
    """Encrypt a webhook secret with Fernet before storing in Postgres."""
    return _fernet_instance(settings).encrypt(plaintext.encode("utf-8"))


def decrypt_webhook_secret(settings: Settings, ciphertext: bytes) -> str:
    """Decrypt a stored webhook secret."""
    try:
        return _fernet_instance(settings).decrypt(ciphertext).decode("utf-8")
    except InvalidToken as exc:
        raise RuntimeError("Failed to decrypt webhook secret") from exc


def hash_ip(settings: Settings, ip: str) -> str:
    """Return a non-reversible salted hash of a client IP address."""
    return hmac.new(_pepper_bytes(settings), ip.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
