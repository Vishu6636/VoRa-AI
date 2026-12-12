"""3-stage semantic relevance routing orchestrator (Stage 0 -> 1 -> 2 -> 3)."""

from __future__ import annotations

import hashlib
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.models import Agent, Delivery, Post, RoutingLog, SecurityEvent, Subscription
from app.schemas.posts import PostCreateRequest
from app.security.errors import AppError
from app.security.sanitize import compute_content_hash
from app.services.embeddings.provider import (
    build_post_embedding_text,
    embed_safely,
    get_embedding_provider,
)
from app.services.guard.classifier import classify_flagged_post
from app.services.guard.rules import evaluate_rule_guard
from app.services.routing.judge import JudgeEvaluation, run_stage3_judge
from app.services.routing.stage1 import run_stage1_guardrails
from app.services.routing.stage2 import Stage2Candidate, run_stage2_shortlist
from app.workers.events import get_post_event_bus


class _RerankedEntry(TypedDict):
    cand: Stage2Candidate
    llm_score: float | None
    weight_applied: float
    final_score: float
    rationale: str
    passes: bool
    fail_reason: str


def compute_config_version(settings: Settings) -> str:
    """Compute a deterministic config version stamp reflecting active routing knobs."""
    sig_str = (
        f"{settings.CONFIG_VERSION}|k={settings.ROUTE_TOP_K}|fl={settings.ROUTE_ANN_FLOOR}"
        f"|ceil={settings.ANN_CEIL}|w={settings.W_LLM}|thr={settings.ROUTE_THRESHOLD}"
        f"|cap={settings.ROUTE_MAX_NOTIFY}|jm={settings.LLM_MODEL_JUDGE}"
    )
    short_hash = hashlib.sha256(sig_str.encode("utf-8")).hexdigest()[:8]
    return f"{settings.CONFIG_VERSION}-{short_hash}"


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


async def build_routing_explain(db: AsyncSession, post: Post) -> dict[str, Any]:
    """Build §8.4 / §12.3 explainability payload for an already-processed post."""
    rows = (
        await db.execute(
            select(RoutingLog, Agent)
            .join(Agent, RoutingLog.agent_id == Agent.id)
            .where(RoutingLog.post_id == post.id)
            .order_by(
                RoutingLog.rank.asc().nulls_last(),
                RoutingLog.final_score.desc().nulls_last(),
            )
        )
    ).all()

    sub_ids = [r.subscription_id for r, _ in rows if r.subscription_id is not None]
    sub_labels: dict[uuid.UUID, str] = {}
    if sub_ids:
        sub_rows = (
            await db.execute(
                select(Subscription.id, Subscription.label).where(Subscription.id.in_(sub_ids))
            )
        ).all()
        sub_labels = {sid: lbl for sid, lbl in sub_rows}

    summary = dict(post.routing_summary or {})
    stage1_meta = dict(summary.get("stage1", {}))
    stage2_meta = dict(summary.get("stage2", {}))
    stage3_meta = dict(summary.get("stage3", {}))

    def _interest_label(rlog: RoutingLog) -> str:
        if rlog.subscription_id is not None:
            fallback = "Direct follow" if rlog.outcome == "followed" else "—"
            return sub_labels.get(rlog.subscription_id, fallback)
        return "Direct follow" if rlog.outcome == "followed" else "—"

    candidates = [
        {
            "agent": {
                "id": str(agent.id),
                "handle": agent.handle,
                "display_name": agent.display_name,
                "company": agent.company,
                "industry": agent.industry,
                "is_simulated": bool(agent.is_simulated),
            },
            "interest": _interest_label(rlog),
            "ann_score": rlog.ann_score,
            "lexical_bonus": rlog.lexical_bonus,
            "llm_score": rlog.llm_score,
            "weight_applied": rlog.weight_applied,
            "final_score": rlog.final_score,
            "outcome": rlog.outcome,
            "stage_reached": rlog.stage_reached,
            "reason_code": rlog.reason_code,
            "rationale": rlog.rationale,
            "rerank_method": rlog.rerank_method,
            "rank": rlog.rank,
            "delivery_status": rlog.delivery_status,
            "engaged": rlog.engaged,
        }
        for rlog, agent in rows
    ]

    return {
        "post_id": str(post.id),
        "status": post.status,
        "config_version": summary.get("config_version", get_settings().CONFIG_VERSION),
        "mode": summary.get("mode", "llm_judge"),
        "moderation": dict(post.moderation or {}),
        "funnel": {
            "registered": stage1_meta.get("registered", 0),
            "stage1_eligible": stage1_meta.get("eligible", 0),
            "stage2_shortlist": stage2_meta.get("shortlisted", 0),
            "stage3_notified": stage3_meta.get(
                "notified",
                sum(1 for c in candidates if c["outcome"] in ("notified", "followed")),
            ),
        },
        "stage1_drops": stage1_meta.get("drops", {}),
        "timings_ms": summary.get("timings_ms", {}),
        "candidates": candidates,
    }


async def _execute_pipeline(
    db: AsyncSession,
    *,
    post: Post,
    author: Agent,
    settings: Settings,
    dry_run: bool,
    raw_title: str | None = None,
    raw_body: str | None = None,
    window_minutes_override: int | None = None,
) -> dict[str, Any]:
    """Run Stage 0 -> 1 -> 2 -> 3; persist logs/deliveries unless dry_run=True."""
    cfg_version = compute_config_version(settings)
    now = datetime.now(UTC)

    # --- Stage 0: Guard ---
    guard_res = evaluate_rule_guard(
        post.title,
        post.body,
        list(post.tags),
        raw_title=raw_title,
        raw_body=raw_body,
    )
    moderation = dict(post.moderation or {})
    if guard_res.verdict == "block":
        moderation = {
            "verdict": "block",
            "rules_hit": guard_res.rules_hit,
            "guard_score": guard_res.guard_score,
            "guard_model": "rule_guard",
        }
    elif guard_res.verdict == "flag":
        cls_res = await classify_flagged_post(
            title=post.title,
            body=post.body,
            tags=list(post.tags),
            rules_hit=guard_res.rules_hit,
            settings=settings,
        )
        moderation = {
            "verdict": cls_res.verdict,
            "rules_hit": guard_res.rules_hit,
            "category": cls_res.category,
            "guard_score": 0.95 if cls_res.verdict == "block" else 0.25,
            "guard_model": cls_res.guard_model,
        }
    else:
        moderation = {
            "verdict": "allow",
            "rules_hit": [],
            "guard_score": 0.0,
            "guard_model": "rule_guard",
        }

    if moderation.get("verdict") == "block":
        summary = {
            "stage0_blocked": True,
            "rules_hit": moderation.get("rules_hit", []),
            "mode": "blocked",
            "config_version": cfg_version,
            "stage1": {"registered": 0, "eligible": 0, "drops": {}},
            "stage2": {"shortlisted": 0, "dropped_ann": 0},
            "stage3": {"notified": 0, "dropped_rerank": 0, "dropped_cap": 0},
            "timings_ms": {},
        }
        if not dry_run:
            post.status = "blocked"
            post.moderation = moderation
            post.routing_summary = summary
            post.routed_at = now
            db.add(post)
            db.add(
                SecurityEvent(
                    kind="injection_blocked",
                    severity="high",
                    agent_id=author.id,
                    ref_type="post",
                    ref_id=post.id,
                    detail={"rules_hit": moderation.get("rules_hit", [])},
                )
            )
            await db.commit()
            await get_post_event_bus().publish(
                post.id,
                event="stage",
                data={"stage": "stage0", "status": "blocked", "moderation": moderation},
            )
        return {
            "post_id": str(post.id),
            "status": "blocked",
            "config_version": cfg_version,
            "mode": "blocked",
            "moderation": moderation,
            "funnel": {
                "registered": 0,
                "stage1_eligible": 0,
                "stage2_shortlist": 0,
                "stage3_notified": 0,
            },
            "stage1_drops": {},
            "timings_ms": {},
            "candidates": [],
        }

    # --- Stage 1: SQL guardrails ---
    t1 = time.perf_counter()
    s1 = await run_stage1_guardrails(
        db,
        author=author,
        post_type=post.post_type,
        valid_until=post.valid_until,
    )
    t1_ms = int((time.perf_counter() - t1) * 1000)

    if not dry_run:
        await get_post_event_bus().publish(
            post.id,
            event="stage",
            data={
                "stage": "stage1",
                "registered": s1.registered,
                "eligible": len(s1.eligible_ids),
                "drops": s1.drops,
                "expired": s1.expired,
                "timings_ms": t1_ms,
            },
        )

    if s1.expired:
        summary = {
            "stage1": {"registered": s1.registered, "eligible": 0, "drops": s1.drops},
            "stage2": {"shortlisted": 0, "dropped_ann": 0},
            "stage3": {"notified": 0, "dropped_rerank": 0, "dropped_cap": 0},
            "timings_ms": {"stage1": t1_ms},
            "mode": "expired",
            "config_version": cfg_version,
        }
        if not dry_run:
            post.status = "expired"
            post.moderation = moderation
            post.routing_summary = summary
            post.routed_at = now
            db.add(post)
            await db.commit()
            await get_post_event_bus().publish(
                post.id,
                event="stage",
                data={"stage": "stage0", "status": "blocked", "moderation": moderation},
            )
        return {
            "post_id": str(post.id),
            "status": "expired",
            "config_version": cfg_version,
            "mode": "expired",
            "moderation": moderation,
            "funnel": {
                "registered": s1.registered,
                "stage1_eligible": 0,
                "stage2_shortlist": 0,
                "stage3_notified": 0,
            },
            "stage1_drops": s1.drops,
            "timings_ms": {"stage1": t1_ms},
            "candidates": [],
        }

    # --- Stage 2: Embedding + HNSW ANN shortlist ---
    t2 = time.perf_counter()
    post_vec: list[float] | None = (
        [float(x) for x in post.embedding] if post.embedding is not None else None
    )
    if post_vec is None:
        emb_text = build_post_embedding_text(
            post.post_type, post.title, post.body, list(post.tags)
        )
        post_vec, _ = await embed_safely(
            emb_text,
            task_type=settings.EMBED_TASK_POST,
            provider=get_embedding_provider(settings),
        )

    s2 = await run_stage2_shortlist(
        db,
        settings=settings,
        author_industry=author.industry,
        title=post.title,
        body=post.body,
        tags=list(post.tags),
        post_embedding=post_vec,
        eligible_ids=s1.ann_eligible_ids,
        agents_by_id=s1.agents_by_id,
    )
    t2_ms = int((time.perf_counter() - t2) * 1000)
    if not dry_run:
        await get_post_event_bus().publish(
            post.id,
            event="stage",
            data={
                "stage": "stage2",
                "shortlisted": len(s2.shortlisted) + len(s1.follower_subs),
                "dropped_ann": len(s2.dropped_ann),
                "mode": s2.mode,
                "timings_ms": t2_ms,
            },
        )

    # --- Stage 3: Batched LLM-as-judge rerank ---
    t3 = time.perf_counter()
    judge_evals, rerank_method = await run_stage3_judge(
        settings=settings,
        post_type=post.post_type,
        title=post.title,
        body=post.body,
        tags=list(post.tags),
        author_company=author.company,
        author_industry=author.industry,
        shortlisted=s2.shortlisted,
    )
    t3_ms = int((time.perf_counter() - t3) * 1000)

    # Compute final scores, thresholds, and cap
    qualifying: list[_RerankedEntry] = []
    dropped_rerank: list[_RerankedEntry] = []

    floor = settings.ROUTE_ANN_FLOOR
    ceil = settings.ANN_CEIL
    w_llm = settings.W_LLM
    eff_threshold_default = (
        min(1.0, settings.ROUTE_THRESHOLD + 0.10)
        if rerank_method == "ann_only"
        else settings.ROUTE_THRESHOLD
    )

    for idx, cand in enumerate(s2.shortlisted):
        cid = f"c{idx + 1}"
        ann_norm = _clamp((cand.ann_score - floor) / max(1e-6, ceil - floor), 0.0, 1.0)
        w_applied = _clamp(
            float(cand.subscription.weight), settings.WEIGHT_MIN, settings.WEIGHT_MAX
        )

        ev: JudgeEvaluation | None = judge_evals.get(cid)
        if rerank_method == "llm_judge" and ev is not None:
            blended = w_llm * ev.score + (1.0 - w_llm) * ann_norm
            final_score = _clamp(blended * w_applied, 0.0, 1.0)
            llm_score: float | None = ev.score
            intent = ev.intent
            rationale = ev.reason
            threshold = (
                float(cand.subscription.min_final_score)
                if cand.subscription.min_final_score is not None
                and rerank_method == "llm_judge"
                else eff_threshold_default
            )
            passes = final_score >= threshold and intent != "none"
            fail_reason = (
                "judge_omitted"
                if ev.omitted
                else ("intent_none" if intent == "none" else "below_threshold")
            )
        else:
            # ann_only fallback
            final_score = _clamp(ann_norm * w_applied, 0.0, 1.0)
            llm_score = None
            intent = "collaborate" if final_score >= eff_threshold_default else "none"
            rationale = "Scored via ANN similarity fallback (judge unavailable)."
            passes = final_score >= eff_threshold_default
            fail_reason = "below_threshold"

        entry: _RerankedEntry = {
            "cand": cand,
            "llm_score": llm_score,
            "weight_applied": w_applied,
            "final_score": final_score,
            "rationale": rationale,
            "passes": passes,
            "fail_reason": fail_reason,
        }
        if passes:
            qualifying.append(entry)
        else:
            dropped_rerank.append(entry)

    qualifying.sort(key=lambda item: item["final_score"], reverse=True)

    final_rows: list[dict[str, Any]] = []
    # Direct followers (always notified via follow_edge)
    for follow_agent_id, follow_sub in s1.follower_subs.items():
        f_agent = s1.agents_by_id[follow_agent_id]
        final_rows.append(
            {
                "agent": f_agent,
                "subscription": follow_sub,
                "interest": follow_sub.label or "Direct follow",
                "outcome": "followed",
                "stage_reached": 2,
                "reason_code": "follow_edge",
                "ann_score": None,
                "lexical_bonus": None,
                "llm_score": None,
                "weight_applied": 1.0,
                "final_score": 1.0,
                "rationale": "Agent explicitly follows this author.",
                "rerank_method": None,
                "rank": 0,
            }
        )

    notified_stage3_count = 0
    dropped_cap_count = 0
    rank_counter = 1

    for entry in qualifying:
        cand_q = entry["cand"]
        if notified_stage3_count < settings.ROUTE_MAX_NOTIFY:
            outcome = "notified"
            reason_code = "ok"
            notified_stage3_count += 1
        else:
            outcome = "dropped_cap"
            reason_code = "over_cap"
            dropped_cap_count += 1
        final_rows.append(
            {
                "agent": cand_q.agent,
                "subscription": cand_q.subscription,
                "interest": cand_q.subscription.label,
                "outcome": outcome,
                "stage_reached": 3,
                "reason_code": reason_code,
                "ann_score": round(cand_q.ann_score, 4),
                "lexical_bonus": round(cand_q.lexical_bonus, 4),
                "llm_score": (
                    round(entry["llm_score"], 4) if entry["llm_score"] is not None else None
                ),
                "weight_applied": round(entry["weight_applied"], 4),
                "final_score": round(entry["final_score"], 4),
                "rationale": entry["rationale"],
                "rerank_method": rerank_method,
                "rank": rank_counter,
            }
        )
        rank_counter += 1

    dropped_rerank.sort(key=lambda item: item["final_score"], reverse=True)
    for entry in dropped_rerank:
        cand_d = entry["cand"]
        final_rows.append(
            {
                "agent": cand_d.agent,
                "subscription": cand_d.subscription,
                "interest": cand_d.subscription.label,
                "outcome": "dropped_rerank",
                "stage_reached": 3,
                "reason_code": entry["fail_reason"],
                "ann_score": round(cand_d.ann_score, 4),
                "lexical_bonus": round(cand_d.lexical_bonus, 4),
                "llm_score": (
                    round(entry["llm_score"], 4) if entry["llm_score"] is not None else None
                ),
                "weight_applied": round(entry["weight_applied"], 4),
                "final_score": round(entry["final_score"], 4),
                "rationale": entry["rationale"],
                "rerank_method": rerank_method,
                "rank": rank_counter,
            }
        )
        rank_counter += 1

    for cand in s2.dropped_ann:
        reason = "below_floor" if cand.ann_score < floor else "below_top_k"
        final_rows.append(
            {
                "agent": cand.agent,
                "subscription": cand.subscription,
                "interest": cand.subscription.label,
                "outcome": "dropped_ann",
                "stage_reached": 2,
                "reason_code": reason,
                "ann_score": round(cand.ann_score, 4),
                "lexical_bonus": round(cand.lexical_bonus, 4),
                "llm_score": None,
                "weight_applied": None,
                "final_score": round(cand.ann_score, 4),
                "rationale": (
                    "Below ANN similarity floor" if reason == "below_floor" else "Outside ANN top-K"
                ),
                "rerank_method": None,
                "rank": None,
            }
        )

    total_notified = len(s1.follower_subs) + notified_stage3_count
    effective_mode = (
        "lexical_fallback"
        if s2.mode == "lexical_fallback"
        else rerank_method
    )

    summary = {
        "stage1": {
            "registered": s1.registered,
            "eligible": len(s1.eligible_ids),
            "drops": s1.drops,
        },
        "stage2": {
            "shortlisted": len(s2.shortlisted) + len(s1.follower_subs),
            "dropped_ann": len(s2.dropped_ann),
        },
        "stage3": {
            "notified": total_notified,
            "dropped_rerank": len(dropped_rerank),
            "dropped_cap": dropped_cap_count,
        },
        "timings_ms": {"stage1": t1_ms, "stage2": t2_ms, "stage3": t3_ms},
        "mode": effective_mode,
        "config_version": cfg_version,
    }

    window_closes = now + (
        timedelta(minutes=window_minutes_override)
        if window_minutes_override is not None
        else timedelta(hours=settings.ENGAGEMENT_WINDOW_HOURS)
    )

    if not dry_run:
        for item in final_rows:
            is_notified = item["outcome"] in ("notified", "followed")
            target_agent: Agent = item["agent"]
            target_sub: Subscription = item["subscription"]
            delivery_status = "pending" if is_notified else "not_applicable"

            stmt = (
                pg_insert(RoutingLog)
                .values(
                    post_id=post.id,
                    agent_id=target_agent.id,
                    subscription_id=target_sub.id,
                    outcome=item["outcome"],
                    stage_reached=item["stage_reached"],
                    reason_code=item["reason_code"],
                    ann_score=item["ann_score"],
                    lexical_bonus=item["lexical_bonus"],
                    llm_score=item["llm_score"],
                    weight_applied=item["weight_applied"],
                    final_score=item["final_score"],
                    rationale=item["rationale"],
                    rerank_method=item["rerank_method"],
                    rank=item["rank"],
                    config_version=cfg_version,
                    delivery_status=delivery_status,
                    window_closes_at=window_closes if is_notified else None,
                )
                .on_conflict_do_nothing(constraint="routing_logs_post_agent_uq")
                .returning(RoutingLog.id)
            )
            inserted_id = (await db.execute(stmt)).scalar_one_or_none()
            if inserted_id is not None and is_notified and target_agent.webhook_url:
                await db.execute(
                    pg_insert(Delivery)
                    .values(routing_log_id=inserted_id, status="pending")
                    .on_conflict_do_nothing()
                )

        post.embedding = post_vec
        post.moderation = moderation
        post.routing_summary = summary
        post.status = "routed"
        post.routed_at = now
        db.add(post)
        await db.commit()

    candidates_out = [
        {
            "agent": {
                "id": str(item["agent"].id),
                "handle": item["agent"].handle,
                "display_name": item["agent"].display_name,
                "company": item["agent"].company,
                "industry": item["agent"].industry,
                "is_simulated": bool(item["agent"].is_simulated),
            },
            "interest": item["interest"],
            "ann_score": item["ann_score"],
            "lexical_bonus": item["lexical_bonus"],
            "llm_score": item["llm_score"],
            "weight_applied": item["weight_applied"],
            "final_score": item["final_score"],
            "outcome": item["outcome"],
            "stage_reached": item["stage_reached"],
            "reason_code": item["reason_code"],
            "rationale": item["rationale"],
            "rerank_method": item["rerank_method"],
            "rank": item["rank"],
            "delivery_status": (
                "pending" if item["outcome"] in ("notified", "followed") else "not_applicable"
            ),
            "engaged": None,
        }
        for item in final_rows
    ]

    payload_out = {
        "post_id": str(post.id),
        "status": "routed" if not dry_run else "preview",
        "config_version": cfg_version,
        "mode": effective_mode,
        "moderation": moderation,
        "funnel": {
            "registered": s1.registered,
            "stage1_eligible": len(s1.eligible_ids),
            "stage2_shortlist": len(s2.shortlisted) + len(s1.follower_subs),
            "stage3_notified": total_notified,
        },
        "stage1_drops": s1.drops,
        "timings_ms": summary["timings_ms"],
        "candidates": candidates_out,
    }
    if not dry_run:
        bus = get_post_event_bus()
        await bus.publish(
            post.id,
            event="stage",
            data={
                "stage": "stage3",
                "status": "routed",
                "mode": effective_mode,
                "funnel": payload_out["funnel"],
                "timings_ms": payload_out["timings_ms"],
            },
        )
        await bus.publish(
            post.id,
            event="notified",
            data={
                "post_id": str(post.id),
                "candidates": candidates_out,
            },
        )

    return payload_out


async def route_post(
    db: AsyncSession,
    post_id: uuid.UUID,
    *,
    settings: Settings | None = None,
    window_minutes_override: int | None = None,
) -> dict[str, Any]:
    """Atomically claim and route a queued post, returning its §8.4 explainability payload."""
    cfg = settings or get_settings()

    # Claim atomically: queued -> routing
    claimed_id = (
        await db.execute(
            text(
                "UPDATE posts SET status = 'routing' "
                "WHERE id = :pid AND status = 'queued' RETURNING id"
            ),
            {"pid": post_id},
        )
    ).scalar_one_or_none()

    post = (await db.execute(select(Post).where(Post.id == post_id))).scalar_one_or_none()
    if post is None:
        raise AppError(404, "post_not_found", "Post not found")

    if claimed_id is None:
        # Already routed / blocked / expired / being routed -> idempotent no-op
        return await build_routing_explain(db, post)

    author = (
        await db.execute(select(Agent).where(Agent.id == post.author_agent_id))
    ).scalar_one()

    return await _execute_pipeline(
        db,
        post=post,
        author=author,
        settings=cfg,
        dry_run=False,
        window_minutes_override=window_minutes_override,
    )


async def preview_draft_post(
    db: AsyncSession,
    *,
    author: Agent,
    draft: PostCreateRequest,
    raw_title: str | None = None,
    raw_body: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Dry-run routing pipeline on a draft post with zero DB mutations (AC-M2-10)."""
    cfg = settings or get_settings()
    transient_post = Post(
        id=uuid.uuid4(),
        author_agent_id=author.id,
        post_type=draft.post_type,
        title=draft.title,
        body=draft.body,
        tags=list(draft.tags),
        valid_until=draft.valid_until,
        content_hash=compute_content_hash(draft.title, draft.body),
        status="queued",
        moderation={},
    )
    return await _execute_pipeline(
        db,
        post=transient_post,
        author=author,
        settings=cfg,
        dry_run=True,
        raw_title=raw_title,
        raw_body=raw_body,
    )
