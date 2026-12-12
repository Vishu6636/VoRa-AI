"""768-d L2-normalized embedding providers (Gemini + deterministic CI fake)."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

import httpx
import structlog

from app.core.config import Settings, get_settings

logger = structlog.get_logger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Semantic concept clusters so deterministic fake embeddings preserve real-domain similarity
_CONCEPT_CLUSTERS: dict[str, tuple[int, ...]] = {
    "food": (0, 1, 2),
    "restaurant": (0, 1, 3),
    "delivery": (0, 2, 4),
    "swiggy": (0, 1, 2),
    "zomato": (0, 1, 2),
    "dining": (0, 3),
    "quick": (0, 4),
    "commerce": (4, 5, 6),
    "shopping": (4, 5, 6),
    "electronics": (5, 7),
    "fashion": (5, 8),
    "flipkart": (4, 5, 6),
    "upi": (2, 9, 10, 11),
    "payment": (2, 9, 10, 11),
    "payments": (2, 9, 10, 11),
    "cashback": (2, 9, 10, 12),
    "phonepe": (9, 10, 11),
    "card": (2, 10, 12, 13),
    "credit": (10, 12, 13),
    "emi": (10, 12, 13),
    "bank": (10, 12, 13),
    "banking": (10, 12, 13),
    "hdfc": (10, 12, 13),
    "offer": (1, 2, 6, 9, 12),
    "offers": (1, 2, 6, 9, 12),
    "discount": (1, 2, 6, 9, 12),
    "off": (1, 2, 9, 12),
    "diwali": (2, 6, 9, 12, 14),
    "festive": (2, 6, 9, 12, 14),
    "campaign": (2, 9, 12, 14),
    "merchant": (9, 10, 11, 14),
    "auto": (15, 16),
    "automotive": (15, 16),
    "scooter": (15, 16, 17),
    "wheeler": (15, 16),
    "bajaj": (15, 16),
    "dealer": (15, 16),
    "ev": (17, 18, 19),
    "charging": (17, 18, 19),
    "energy": (18, 19, 20),
    "clean": (19, 20),
    "solar": (19, 20),
    "power": (18, 19, 20),
    "tata": (18, 19),
    "travel": (21, 22, 23),
    "flight": (21, 22),
    "flights": (21, 22),
    "hotel": (21, 23),
    "holiday": (21, 22, 23),
    "makemytrip": (21, 22, 23),
}


def l2_normalize(vector: list[float]) -> list[float]:
    """L2-normalize a vector after dimensionality truncation."""
    norm = math.sqrt(sum(v * v for v in vector))
    if norm <= 1e-12:
        out = [0.0] * len(vector)
        if out:
            out[0] = 1.0
        return out
    return [v / norm for v in vector]


def build_interest_embedding_text(
    label: str, description: str, keywords: list[str]
) -> str:
    """Build canonical interest text per SPEC.md §8.1."""
    kw_part = ", ".join(k.strip() for k in keywords if k.strip())
    if kw_part:
        return f"{label}. {description} Keywords: {kw_part}"
    return f"{label}. {description}"


def build_post_embedding_text(post_type: str, title: str, body: str, tags: list[str]) -> str:
    """Build canonical post text for Stage-2 embedding."""
    tag_part = ", ".join(t.strip() for t in tags if t.strip())
    if tag_part:
        return f"[{post_type}] {title}. {body} Tags: {tag_part}"
    return f"[{post_type}] {title}. {body}"


class EmbeddingProvider(Protocol):
    """Protocol for 768-d embedding generators."""

    model_name: str

    async def embed(self, text: str, *, task_type: str) -> list[float]:
        """Return a 768-d L2-normalized embedding vector."""
        ...


class FakeEmbeddingProvider:
    """Deterministic 768-d semantic embedder for tests and CI (FAKE_PROVIDERS=1)."""

    def __init__(self, dim: int = 768) -> None:
        self._dim = dim
        self.model_name = "fake-deterministic-768"

    async def embed(self, text: str, *, task_type: str) -> list[float]:
        """Generate a deterministic, semantically clustered 768-d unit vector."""
        _ = task_type
        vec = [0.0] * self._dim
        tokens = _TOKEN_RE.findall(text.lower())

        for tok in tokens:
            dims = _CONCEPT_CLUSTERS.get(tok)
            if dims:
                for idx in dims:
                    vec[idx] += 1.0
            else:
                # Spread unknown tokens across high indices (64..dim-1) deterministically
                digest = hashlib.sha256(tok.encode("utf-8")).digest()
                bucket = 64 + (int.from_bytes(digest[:4], "big") % (self._dim - 64))
                vec[bucket] += 0.35

        return l2_normalize(vec)


class GeminiEmbeddingProvider:
    """Google AI Studio Gemini embedding provider with post-truncation L2 normalization."""

    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.GEMINI_API_KEY.strip()
        self.model_name = settings.EMBED_MODEL
        self._dim = settings.EMBED_DIM

    async def embed(self, text: str, *, task_type: str) -> list[float]:
        """Call Gemini embedContent API and L2-normalize the 768-d vector."""
        if not self._api_key or self._api_key.startswith("replace_"):
            raise RuntimeError("GEMINI_API_KEY is not configured")

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:embedContent"
        )
        payload = {
            "model": f"models/{self.model_name}",
            "content": {"parts": [{"text": text}]},
            "taskType": task_type,
            "outputDimensionality": self._dim,
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                headers={"x-goog-api-key": self._api_key},
                json=payload,
            )
            resp.raise_for_status()
            values = [float(x) for x in resp.json()["embedding"]["values"]]
        return l2_normalize(values)


def get_embedding_provider(settings: Settings | None = None) -> EmbeddingProvider:
    """Select active embedding provider based on FAKE_PROVIDERS/ENV/API key."""
    cfg = settings or get_settings()
    if cfg.FAKE_PROVIDERS or (cfg.ENV == "test" and not cfg.GEMINI_API_KEY):
        return FakeEmbeddingProvider(dim=cfg.EMBED_DIM)
    return GeminiEmbeddingProvider(cfg)


async def embed_safely(
    text: str,
    *,
    task_type: str,
    provider: EmbeddingProvider | None = None,
) -> tuple[list[float] | None, str | None]:
    """Embed text or return (None, None) so lexical_fallback never breaks writes."""
    settings = get_settings()
    active = provider or get_embedding_provider(settings)
    try:
        vec = await active.embed(text, task_type=task_type)
        return vec, active.model_name
    except Exception as exc:
        logger.warning(
            "embedding_unavailable_lexical_fallback",
            provider=active.model_name,
            error_type=type(exc).__name__,
        )
        return None, None
