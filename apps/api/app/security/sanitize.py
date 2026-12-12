"""Unicode normalization, invisible-character stripping, and content hashing."""

from __future__ import annotations

import hashlib
import re
import unicodedata

# Zero-width, directional override, and BOM format characters
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"[^\S\n]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")

RESERVED_HANDLES = frozenset(
    {
        "admin",
        "administrator",
        "all",
        "api",
        "audit",
        "demo",
        "hardware",
        "healthz",
        "me",
        "metrics",
        "network",
        "playground",
        "readyz",
        "root",
        "sim",
        "system",
        "version",
        "vora",
        "vora-ai",
    }
)


def normalize_text(value: str, *, multiline: bool = True) -> str:
    """Apply NFKC normalization and strip invisible/control/HTML markup."""
    text = unicodedata.normalize("NFKC", value)
    text = _INVISIBLE_RE.sub("", text)
    text = _HTML_TAG_RE.sub("", text)

    cleaned_chars: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        if ch == "\n" and multiline:
            cleaned_chars.append("\n")
        elif ch == "\t":
            cleaned_chars.append(" ")
        elif cat.startswith("C"):
            # Drop control, format, surrogate, private-use characters
            continue
        else:
            cleaned_chars.append(ch)

    normalized = "".join(cleaned_chars)
    normalized = _MULTI_SPACE_RE.sub(" ", normalized)
    if multiline:
        normalized = "\n".join(line.strip() for line in normalized.splitlines())
        normalized = _MULTI_NEWLINE_RE.sub("\n\n", normalized)
    return normalized.strip()


def compute_content_hash(title: str, body: str) -> bytes:
    """Compute SHA-256 hash over normalized lowercased title and body."""
    canonical = f"{normalize_text(title, multiline=False).lower()}\n{normalize_text(body).lower()}"
    return hashlib.sha256(canonical.encode("utf-8")).digest()
