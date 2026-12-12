"""Stage 3 batched LLM-as-judge reranker with data-only prompt and ann_only fallback."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

import httpx
import structlog
from pydantic import Field

from app.core.config import Settings
from app.schemas.common import StrictModel
from app.services.llm.client import GroqJSONClient, build_data_only_messages
from app.services.routing.stage2 import Stage2Candidate

logger = structlog.get_logger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9-]+")


class JudgeItemOutput(StrictModel):
    """Strict per-candidate judge evaluation."""

    cid: str = Field(min_length=2, max_length=16)
    score: float = Field(ge=0.0, le=1.0)
    intent: Literal["collaborate", "inform", "none"]
    reason: str = Field(min_length=3, max_length=140)


class JudgeBatchOutput(StrictModel):
    """Strict batched judge JSON output."""

    results: list[JudgeItemOutput]


@dataclass(frozen=True)
class JudgeEvaluation:
    """Normalized judge output per candidate cid."""

    score: float
    intent: Literal["collaborate", "inform", "none"]
    reason: str
    omitted: bool = False


_JUDGE_SYSTEM_PROMPT = (
    "You are the relevance reranking judge for VoRa AI, a B2B company-agent network. "
    "Evaluate how relevant a published post is to each candidate agent's company, industry, "
    "and declared interest. Distinguish genuine partnership/business overlap from superficial "
    "keyword overlap (e.g., an e-commerce site is rarely relevant to a local restaurant offer; "
    "payments/banking partners ARE relevant to merchant/food/retail/travel payment tie-ins; "
    "automotive/energy agents are only relevant to mobility/EV/charging/financing topics).\n"
    "Output ONLY JSON matching:\n"
    '{"results":[{"cid":"c1","score":0.0,'
    '"intent":"collaborate|inform|none","reason":"<=140 chars"}]}'
)


def _fake_judge_score(
    *,
    post_type: str,
    title: str,
    body: str,
    tags: list[str],
    author_industry: str,
    cand: Stage2Candidate,
) -> JudgeEvaluation:
    """Deterministic domain-aware judge used only when FAKE_PROVIDERS=1."""
    post_text = f"{title} {body} {' '.join(tags)}".lower()
    post_tokens = set(_TOKEN_RE.findall(post_text))
    cand_industry = cand.agent.industry.lower()
    interest_text = (
        f"{cand.subscription.label} {cand.subscription.description or ''} "
        f"{' '.join(cand.subscription.keywords)}"
    ).lower()
    interest_tokens = set(_TOKEN_RE.findall(interest_text))

    is_food_post = bool(
        {"food", "delivery", "deliveries", "restaurant", "dining", "swiggy", "zomato"} & post_tokens
    )
    is_ecommerce_post = bool(
        {"ecommerce", "e-commerce", "electronics", "smartphone", "fashion", "flipkart"}
        & post_tokens
    )
    is_ev_post = bool({"ev", "charging", "charger", "scooter", "chetak", "solar"} & post_tokens)
    is_travel_post = bool(
        {"flight", "flights", "hotel", "hotels", "holiday", "travel"} & post_tokens
    )
    is_auto_fin_post = bool(
        {"two-wheeler", "motorcycle", "scooter", "financing", "loan", "dealer"} & post_tokens
    )
    is_payment_mention = bool(
        {"upi", "cashback", "card", "emi", "payment", "payments", "checkout", "pay"} & post_tokens
    )
    is_commercial_offer = post_type in ("offer", "partnership_request")

    # Payments & Banking evaluate commercial tie-in potential
    if cand_industry == "payments":
        if is_commercial_offer and (
            is_food_post or is_ecommerce_post or is_travel_post or is_payment_mention
        ):
            return JudgeEvaluation(
                score=0.90,
                intent="collaborate",
                reason=f"{cand.agent.company} can attach UPI cashback/checkout offers.",
            )
        if is_ev_post:
            return JudgeEvaluation(
                score=0.45,
                intent="inform",
                reason="Limited direct UPI consumer promotion opportunity in OEM charging.",
            )
        return JudgeEvaluation(
            score=0.18,
            intent="none",
            reason="Post lacks merchant consumer payment checkout overlap.",
        )

    if cand_industry == "banking":
        if (is_commercial_offer or is_auto_fin_post) and (
            is_food_post
            or is_ecommerce_post
            or is_travel_post
            or is_ev_post
            or is_auto_fin_post
            or is_payment_mention
        ):
            return JudgeEvaluation(
                score=0.86,
                intent="collaborate",
                reason=f"{cand.agent.company} aligns via card discount or EMI/EV financing.",
            )
        return JudgeEvaluation(
            score=0.20,
            intent="none",
            reason="No credit-card, EMI, or retail financing fit.",
        )

    if cand_industry == "energy":
        if is_ev_post or bool({"energy", "power", "solar", "grid", "fleet"} & post_tokens):
            return JudgeEvaluation(
                score=0.92,
                intent="collaborate",
                reason=f"{cand.agent.company} supplies EV charging or clean-energy infrastructure.",
            )
        return JudgeEvaluation(
            score=0.06,
            intent="none",
            reason="Unrelated to EV charging networks or clean energy.",
        )

    if cand_industry == "automotive":
        if is_ev_post or is_auto_fin_post or bool({"automotive", "vehicle"} & post_tokens):
            return JudgeEvaluation(
                score=0.84,
                intent="collaborate",
                reason=f"{cand.agent.company} ties directly to two-wheeler or EV mobility.",
            )
        return JudgeEvaluation(
            score=0.06,
            intent="none",
            reason="Two-wheeler automotive agent has no overlap with this vertical.",
        )

    if cand_industry == "travel":
        if is_travel_post:
            return JudgeEvaluation(
                score=0.88,
                intent="collaborate",
                reason=f"{cand.agent.company} directly matches flight, hotel, or holiday offers.",
            )
        return JudgeEvaluation(
            score=0.10,
            intent="none",
            reason="Travel agent is unrelated to non-travel merchant offers.",
        )

    if cand_industry == "food delivery":
        if is_food_post:
            return JudgeEvaluation(
                score=0.82,
                intent="collaborate",
                reason="Food delivery vertical aligns with restaurant and dining offers.",
            )
        return JudgeEvaluation(
            score=0.15,
            intent="none",
            reason="Post falls outside food delivery and restaurant campaigns.",
        )

    if cand_industry == "e-commerce":
        if is_ecommerce_post:
            return JudgeEvaluation(
                score=0.88,
                intent="collaborate",
                reason="Direct e-commerce retail and marketplace category alignment.",
            )
        if is_food_post and ("festive" in post_tokens or "diwali" in post_tokens):
            return JudgeEvaluation(
                score=0.38,
                intent="inform",
                reason="Festive overlap only; local food delivery sits outside retail marketplace.",
            )
        return JudgeEvaluation(
            score=0.16,
            intent="none",
            reason="Outside core retail e-commerce marketplace categories.",
        )

    # Generic fallback for dynamically registered agents in tests
    overlap = len(post_tokens & interest_tokens)
    if cand_industry == author_industry.lower() or overlap >= 3:
        return JudgeEvaluation(
            score=min(0.92, 0.65 + 0.06 * overlap),
            intent="collaborate",
            reason="Strong domain and interest keyword alignment.",
        )
    if overlap >= 1:
        return JudgeEvaluation(
            score=0.42,
            intent="inform",
            reason="Partial keyword overlap without clear partnership intent.",
        )
    return JudgeEvaluation(
        score=0.10,
        intent="none",
        reason="No clear vertical or interest alignment.",
    )


async def run_stage3_judge(
    *,
    settings: Settings,
    post_type: str,
    title: str,
    body: str,
    tags: list[str],
    author_company: str,
    author_industry: str,
    shortlisted: list[Stage2Candidate],
) -> tuple[dict[str, JudgeEvaluation], str]:
    """Run one batched LLM judge call for Stage-2 candidates or return ann_only fallback."""
    if not shortlisted:
        return {}, "llm_judge"

    cid_map: dict[str, Stage2Candidate] = {
        f"c{i + 1}": cand for i, cand in enumerate(shortlisted)
    }

    if settings.FAKE_PROVIDERS or (settings.ENV == "test" and not settings.GROQ_API_KEY):
        fake_evals = {
            cid: _fake_judge_score(
                post_type=post_type,
                title=title,
                body=body,
                tags=tags,
                author_industry=author_industry,
                cand=cand,
            )
            for cid, cand in cid_map.items()
        }
        return fake_evals, "llm_judge"

    candidates_payload = [
        {
            "cid": cid,
            "company": cand.agent.company,
            "industry": cand.agent.industry,
            "about": cand.agent.about,
            "interest_label": cand.subscription.label,
            "interest_description": cand.subscription.description or "",
        }
        for cid, cand in cid_map.items()
    ]
    messages = build_data_only_messages(
        system_instruction=_JUDGE_SYSTEM_PROMPT,
        untrusted_payload={
            "post": {
                "type": post_type,
                "title": title,
                "body": body,
                "tags": tags,
                "author_company": author_company,
                "author_industry": author_industry,
            },
            "candidates": candidates_payload,
        },
    )

    client = GroqJSONClient(settings)
    try:
        out = await client.complete_json(
            model=settings.LLM_MODEL_JUDGE,
            messages=messages,
            response_model=JudgeBatchOutput,
            timeout_s=float(settings.JUDGE_TIMEOUT_S),
            max_tokens=1200,
        )
    except Exception as exc:
        status_code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        logger.warning(
            "stage3_judge_ann_only_fallback",
            error_type=type(exc).__name__,
            status_code=status_code,
        )
        return {}, "ann_only"

    evals: dict[str, JudgeEvaluation] = {}
    for item in out.results:
        # Reject hallucinated/injected cids not present in our server map
        if item.cid not in cid_map:
            continue
        if item.cid not in evals:
            evals[item.cid] = JudgeEvaluation(
                score=float(item.score),
                intent=item.intent,
                reason=item.reason[:140],
            )

    for cid in cid_map:
        if cid not in evals:
            evals[cid] = JudgeEvaluation(
                score=0.0,
                intent="none",
                reason="Candidate omitted by judge",
                omitted=True,
            )

    return evals, "llm_judge"
