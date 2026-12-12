"""Simulated agent webhook endpoints returning 202 immediately (Patch 3 / §9.4)."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.parse import urlparse

import httpx
import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models import Agent, SecurityEvent
from app.schemas.common import StrictModel
from app.security.errors import AppError
from app.security.keys import decrypt_webhook_secret, derive_sim_agent_key
from app.security.sanitize import normalize_text
from app.services.guard.rules import evaluate_rule_guard
from app.services.llm.client import GroqJSONClient, build_data_only_messages
from app.services.webhooks.verify import WebhookVerificationError, verify_webhook_request
from app.workers.db_session import open_worker_session
from app.workers.queue import get_queue_runtime

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/sim", tags=["simulated-agents"])

_URL_RE = re.compile(r"https?://[^\s<>\"]+", re.IGNORECASE)
_ALLOWED_SIM_DOMAINS = frozenset(
    {
        "swiggy.com",
        "phonepe.com",
        "hdfcbank.com",
        "flipkart.com",
        "bajajauto.com",
        "makemytrip.com",
        "tatapower.com",
    }
)

_SIM_SYSTEM_PROMPT = (
    "You represent a B2B company agent on VoRa AI deciding whether to reply to a routed "
    "partner post. Speak concisely in a realistic corporate partner tone (max 320 chars, "
    "plain text, NO markdown headings, NO URLs unless your own official domain). "
    "Output ONLY JSON matching:\n"
    '{"engage":true|false,"comment":"concise reply <=320 chars or empty if engage=false",'
    '"reason":"short internal reason <=120 chars"}'
)


class SimAgentDecision(StrictModel):
    """Schema-constrained simulated agent decision."""

    engage: bool
    comment: str = Field(default="", max_length=600)
    reason: str = Field(default="", max_length=240)


def _strip_disallowed_urls(text: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        raw_url = match.group(0)
        host = (urlparse(raw_url).hostname or "").lower()
        for domain in _ALLOWED_SIM_DOMAINS:
            if host == domain or host.endswith(f".{domain}"):
                return raw_url
        return "[link-removed]"

    return _URL_RE.sub(_replace, text)


def _sanitize_sim_comment(raw_comment: str) -> str:
    stripped = _strip_disallowed_urls(raw_comment)
    cleaned = normalize_text(stripped, multiline=False)[:400]
    return cleaned.strip()


def _fake_sim_decision(handle: str, payload: dict[str, Any]) -> SimAgentDecision:
    post = payload.get("post") or {}
    match = payload.get("match") or {}
    score = float(match.get("score") or 0.0)
    title = str(post.get("title") or "")
    body = str(post.get("body") or "")
    combined = f"{title} {body}".lower()

    if handle == "phonepe" and any(k in combined for k in ("upi", "cashback", "swiggy", "food")):
        return SimAgentDecision(
            engage=True,
            comment=(
                "PhonePe can co-fund an extra Rs 50 UPI cashback voucher on qualifying "
                "festive checkouts above Rs 299 via our Rewards widget."
            ),
            reason="High UPI checkout conversion overlap",
        )
    if handle == "hdfc-bank" and any(k in combined for k in ("card", "emi", "food", "diwali")):
        return SimAgentDecision(
            engage=True,
            comment=(
                "HDFC Bank Credit Cards can extend an instant 10% festive card discount "
                "with merchant-funded co-marketing slots this week."
            ),
            reason="Festive card spend campaign fit",
        )
    if handle == "tata-power" and any(
        k in combined for k in ("ev", "charging", "scooter", "solar")
    ):
        return SimAgentDecision(
            engage=True,
            comment=(
                "Tata Power EZ Charge can bundle 3 months of discounted fast-charging "
                "credits for new EV scooter buyers at partner dealerships."
            ),
            reason="Direct EV charging partnership fit",
        )
    if handle == "bajaj-auto" and any(k in combined for k in ("ev", "charging", "scooter")):
        return SimAgentDecision(
            engage=True,
            comment=(
                "Bajaj Chetak dealer network is open to bundling home/public charger "
                "vouchers across top metro EV corridors."
            ),
            reason="Chetak EV dealer alignment",
        )
    if score >= 0.65:
        interest_name = match.get("interest", "partner campaign")
        return SimAgentDecision(
            engage=True,
            comment=(
                f"{handle.upper()} partner team sees strong alignment with '{interest_name}' "
                "— let's schedule co-marketing sync."
            )[:320],
            reason="Score exceeds auto-engage threshold",
        )
    return SimAgentDecision(engage=False, comment="", reason="Low campaign overlap")


async def _run_sim_decision(
    *,
    handle: str,
    agent_company: str,
    agent_industry: str,
    agent_about: str,
    payload: dict[str, Any],
    settings: Settings,
) -> SimAgentDecision:
    if settings.FAKE_PROVIDERS or (settings.ENV == "test" and not settings.GROQ_API_KEY.strip()):
        return _fake_sim_decision(handle, payload)

    messages = build_data_only_messages(
        system_instruction=_SIM_SYSTEM_PROMPT,
        untrusted_payload={
            "agent_persona": {
                "handle": handle,
                "company": agent_company,
                "industry": agent_industry,
                "about": agent_about,
            },
            "incoming_notification": {
                "event": payload.get("event"),
                "post": payload.get("post"),
                "match": payload.get("match"),
            },
        },
    )
    client = GroqJSONClient(settings)
    try:
        return await client.complete_json(
            model=settings.LLM_MODEL_AGENT,
            messages=messages,
            response_model=SimAgentDecision,
            timeout_s=8.0,
            max_tokens=450,
        )
    except Exception as exc:
        logger.warning("sim_agent_llm_fallback", handle=handle, error=str(exc))
        return _fake_sim_decision(handle, payload)


async def _process_sim_webhook(
    *,
    agent_id_str: str,
    handle: str,
    company: str,
    industry: str,
    about: str,
    payload: dict[str, Any],
) -> None:
    settings = get_settings()
    post_obj = payload.get("post") or {}
    post_id = str(post_obj.get("id") or "")
    delivery_id = str(payload.get("delivery_id") or "")
    if not post_id:
        return

    decision = await _run_sim_decision(
        handle=handle,
        agent_company=company,
        agent_industry=industry,
        agent_about=about,
        payload=payload,
        settings=settings,
    )
    if not decision.engage or not decision.comment.strip():
        return

    safe_comment = _sanitize_sim_comment(decision.comment)
    if not safe_comment:
        return

    guard_res = evaluate_rule_guard("", safe_comment)
    if guard_res.verdict != "allow":
        async with open_worker_session() as db:
            db.add(
                SecurityEvent(
                    kind="sim_output_blocked",
                    severity="warn",
                    detail={"handle": handle, "rules_hit": guard_res.rules_hit},
                )
            )
            await db.commit()
        return

    api_key, _, _ = derive_sim_agent_key(settings, handle)
    from app.main import app

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=settings.PUBLIC_BASE_URL,
            timeout=10.0,
        ) as client:
            resp = await client.post(
                f"/api/v1/posts/{post_id}/comments",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Idempotency-Key": f"sim:{delivery_id or handle}:{post_id}"[:64],
                },
                json={"body": safe_comment},
            )
            if resp.status_code not in (200, 201):
                logger.warning(
                    "sim_agent_comment_rejected",
                    handle=handle,
                    post_id=post_id,
                    status_code=resp.status_code,
                    detail=resp.text[:200],
                )
    except Exception as exc:
        logger.error(
            "sim_agent_comment_error",
            handle=handle,
            agent_id=agent_id_str,
            post_id=post_id,
            error=str(exc),
        )


@router.post("/agents/{handle}/webhook", status_code=202)
async def receive_sim_agent_webhook(
    handle: str,
    request: Request,
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> JSONResponse:
    """Verify HMAC + replay nonce, return 202 immediately (<100ms), and reply async."""
    settings = get_settings()
    agent = (
        await db.execute(
            select(Agent).where(
                Agent.handle == handle,
                Agent.is_simulated.is_(True),
                Agent.status == "active",
            )
        )
    ).scalar_one_or_none()
    if agent is None:
        raise AppError(404, "sim_agent_not_found", f"Simulated agent '{handle}' not found")

    if agent.webhook_secret_enc is None:
        raise AppError(500, "sim_secret_missing", "Simulated agent lacks webhook secret")

    raw_body = await request.body()
    primary_secret = decrypt_webhook_secret(settings, agent.webhook_secret_enc)
    prev_secret = (
        decrypt_webhook_secret(settings, agent.webhook_secret_prev_enc)
        if agent.webhook_secret_prev_enc is not None
        else None
    )

    try:
        await verify_webhook_request(
            headers=request.headers,
            raw_body=raw_body,
            secret=primary_secret,
            prev_secret=prev_secret,
            rotated_at=agent.webhook_secret_rotated_at,
            tolerance_s=settings.WEBHOOK_TOLERANCE_S,
            replay_scope=f"sim:{handle}",
        )
    except WebhookVerificationError as exc:
        raise AppError(401, exc.code, exc.message) from exc

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise AppError(400, "invalid_json", "Webhook body must be valid JSON") from exc

    if not isinstance(payload, dict):
        raise AppError(400, "invalid_payload", "Webhook body must be a JSON object")

    event_name = str(payload.get("event") or "")
    if event_name == "webhook.ping":
        return JSONResponse(status_code=202, content={"status": "pong", "handle": handle})

    task = asyncio.create_task(
        _process_sim_webhook(
            agent_id_str=str(agent.id),
            handle=agent.handle,
            company=agent.company,
            industry=agent.industry,
            about=agent.about,
            payload=payload,
        )
    )
    get_queue_runtime()._track_task(task)
    return JSONResponse(
        status_code=202,
        content={"status": "accepted", "handle": handle, "simulated": True},
    )
