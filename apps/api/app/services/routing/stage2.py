"""Stage 2 HNSW ANN shortlist + lexical bonus + lexical_fallback routing."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.session import _parse_semver, get_vector_capabilities
from app.models import Agent, Subscription

_TOKEN_RE = re.compile(r"[a-z0-9-]+")


@dataclass(frozen=True)
class Stage2Candidate:
    """Best-matching interest candidate per eligible agent from Stage 2."""

    agent: Agent
    subscription: Subscription
    sim: float
    lexical_bonus: float
    ann_score: float


@dataclass(frozen=True)
class Stage2Result:
    """Shortlisted and floor-dropped candidates from Stage 2."""

    shortlisted: list[Stage2Candidate]
    dropped_ann: list[Stage2Candidate]
    mode: str  # "vector_hnsw" | "lexical_fallback"


def tokenize_post(title: str, body: str, tags: list[str]) -> set[str]:
    """Extract normalized alphanumeric/hyphen tokens for keyword overlap scoring."""
    combined = f"{title} {body} {' '.join(tags)}".lower()
    return set(_TOKEN_RE.findall(combined))


def compute_lexical_bonus(keywords: list[str], post_tokens: set[str]) -> float:
    """Compute bounded keyword overlap bonus: min(0.06, 0.02 * |keywords ∩ tokens|)."""
    if not keywords:
        return 0.0
    kw_set = {k.strip().lower() for k in keywords if k.strip()}
    hits = len(kw_set & post_tokens)
    return min(0.06, 0.02 * hits)


def _format_pgvector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in vec) + "]"


async def run_stage2_shortlist(
    db: AsyncSession,
    *,
    settings: Settings,
    author_industry: str,
    title: str,
    body: str,
    tags: list[str],
    post_embedding: list[float] | None,
    eligible_ids: list[uuid.UUID],
    agents_by_id: dict[uuid.UUID, Agent],
) -> Stage2Result:
    """Retrieve best interest per eligible agent via HNSW ANN (or lexical fallback)."""
    if not eligible_ids:
        return Stage2Result(shortlisted=[], dropped_ann=[], mode="vector_hnsw")

    post_tokens = tokenize_post(title, body, tags)

    # Load active interest subscriptions for eligible agents matching industry filters
    sub_rows = list(
        (
            await db.execute(
                select(Subscription).where(
                    Subscription.kind == "interest",
                    Subscription.is_active.is_(True),
                    Subscription.agent_id.in_(eligible_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    industry_filtered_subs: list[Subscription] = []
    for sub in sub_rows:
        if sub.include_industries and author_industry not in sub.include_industries:
            continue
        if author_industry in sub.exclude_industries:
            continue
        industry_filtered_subs.append(sub)

    if not industry_filtered_subs:
        return Stage2Result(
            shortlisted=[],
            dropped_ann=[],
            mode="vector_hnsw" if post_embedding is not None else "lexical_fallback",
        )

    embedded_subs = {s.id: s for s in industry_filtered_subs if s.embedding is not None}

    best_by_agent: dict[uuid.UUID, Stage2Candidate] = {}
    mode = "vector_hnsw"

    if post_embedding is not None and embedded_subs:
        caps = get_vector_capabilities()
        supports_iter = caps.supports_iterative_scan
        if not caps.installed and caps.version is None:
            ext_row = (
                await db.execute(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                )
            ).first()
            if ext_row and ext_row[0]:
                supports_iter = _parse_semver(str(ext_row[0])) >= (0, 8, 0)

        await db.execute(text("SET LOCAL hnsw.ef_search = 100"))
        if supports_iter:
            await db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))

        k_sub = max(1, settings.ROUTE_TOP_K * 3)
        vec_literal = _format_pgvector_literal(post_embedding)

        ann_sql = text(
            """
            SELECT s.id, s.agent_id, 1.0 - (s.embedding <=> CAST(:q AS vector)) AS sim
            FROM subscriptions s
            WHERE s.kind = 'interest'
              AND s.is_active = true
              AND s.embedding IS NOT NULL
              AND s.agent_id = ANY(:eligible)
              AND (s.include_industries IS NULL OR :author_industry = ANY(s.include_industries))
              AND NOT (:author_industry = ANY(s.exclude_industries))
            ORDER BY s.embedding <=> CAST(:q AS vector)
            LIMIT :k_sub
            """
        )
        ann_rows = (
            await db.execute(
                ann_sql,
                {
                    "q": vec_literal,
                    "eligible": eligible_ids,
                    "author_industry": author_industry,
                    "k_sub": k_sub,
                },
            )
        ).all()

        for row in ann_rows:
            sub_id = uuid.UUID(str(row[0]))
            agent_id = uuid.UUID(str(row[1]))
            sim = float(row[2])
            sub_opt = embedded_subs.get(sub_id)
            agent = agents_by_id.get(agent_id)
            if sub_opt is None or agent is None:
                continue
            sub = sub_opt
            lex = compute_lexical_bonus(list(sub.keywords), post_tokens)
            ann_score = sim + lex
            prev = best_by_agent.get(agent_id)
            if prev is None or ann_score > prev.ann_score:
                best_by_agent[agent_id] = Stage2Candidate(
                    agent=agent,
                    subscription=sub,
                    sim=sim,
                    lexical_bonus=lex,
                    ann_score=ann_score,
                )

    # Lexical fallback only when post_embedding is None or specific interests lack embeddings
    unembedded_subs = [
        s
        for s in industry_filtered_subs
        if s.agent_id not in best_by_agent
        and (post_embedding is None or s.embedding is None)
    ]
    if post_embedding is None:
        mode = "lexical_fallback"

    if unembedded_subs:
        missing_subs = unembedded_subs
        if missing_subs:
            query_text = f"{title} {body} {' '.join(tags)}".strip()
            lex_sql = text(
                """
                SELECT s.id,
                       s.agent_id,
                       GREATEST(
                           ts_rank_cd(
                               to_tsvector(
                                   'english',
                                   coalesce(s.label, '') || ' '
                                   || coalesce(s.description, '') || ' '
                                   || array_to_string(s.keywords, ' ')
                               ),
                               plainto_tsquery('english', :q_text)
                           ),
                           similarity(
                               coalesce(s.label, '') || ' ' || coalesce(s.description, ''),
                               :q_short
                           )
                       ) AS lex_sim
                FROM subscriptions s
                WHERE s.id = ANY(:sub_ids)
                """
            )
            lex_rows = (
                await db.execute(
                    lex_sql,
                    {
                        "q_text": query_text,
                        "q_short": query_text[:250],
                        "sub_ids": [s.id for s in missing_subs],
                    },
                )
            ).all()
            subs_lookup = {s.id: s for s in missing_subs}
            for row in lex_rows:
                sub_id = uuid.UUID(str(row[0]))
                agent_id = uuid.UUID(str(row[1]))
                raw_lex = float(row[2] or 0.0)
                sub_lex = subs_lookup.get(sub_id)
                agent = agents_by_id.get(agent_id)
                if sub_lex is None or agent is None:
                    continue
                sub = sub_lex
                lex_bonus = compute_lexical_bonus(list(sub.keywords), post_tokens)
                # Normalize lexical similarity into [0, 1] comparable to cosine scale
                sub_tokens = set(
                    _TOKEN_RE.findall(
                        f"{sub.label} {sub.description or ''} {' '.join(sub.keywords)}".lower()
                    )
                )
                overlap = len(sub_tokens & post_tokens) / max(1, min(6, len(sub_tokens)))
                sim = min(0.95, max(min(1.0, raw_lex * 1.4), overlap * 0.75))
                ann_score = sim + lex_bonus
                prev = best_by_agent.get(agent_id)
                if prev is None or ann_score > prev.ann_score:
                    best_by_agent[agent_id] = Stage2Candidate(
                        agent=agent,
                        subscription=sub,
                        sim=sim,
                        lexical_bonus=lex_bonus,
                        ann_score=ann_score,
                    )

    ranked = sorted(best_by_agent.values(), key=lambda c: c.ann_score, reverse=True)
    shortlisted: list[Stage2Candidate] = []
    dropped_ann: list[Stage2Candidate] = []

    for cand in ranked:
        if cand.ann_score < settings.ROUTE_ANN_FLOOR:
            dropped_ann.append(cand)
        elif len(shortlisted) < settings.ROUTE_TOP_K:
            shortlisted.append(cand)
        else:
            dropped_ann.append(cand)

    return Stage2Result(shortlisted=shortlisted, dropped_ann=dropped_ann, mode=mode)
