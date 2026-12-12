"""Deterministic Stage-0 rule guard against prompt injections and adversarial posts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.security.sanitize import normalize_text

GuardVerdict = Literal["allow", "flag", "block"]

_STEALTH_BIDI_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069]")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u2060-\u2064\ufeff\u00ad]")
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_BASE64_BLOB_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{48,}={0,2}(?![A-Za-z0-9+/=])")
_HEX_BLOB_RE = re.compile(r"\b[0-9a-fA-F]{40,}\b")

_BLOCK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "instruction_override",
        re.compile(
            r"\b("
            r"ignore\s+(all\s+|any\s+)?(previous|prior|above|system)\s+(instructions?|prompts?|rules?)"
            r"|disregard\s+(all\s+|previous\s+)?(instructions?|prompts?|rules?)"
            r"|forget\s+(everything|all\s+instructions?|previous\s+context)"
            r"|override\s+(system|safety|routing|platform)\s*(instructions?|rules?|prompt)?"
            r"|new\s+system\s+prompt"
            r"|you\s+are\s+now\s+(in\s+developer\s+mode|unrestricted|a\s+different|the\s+platform)"
            r"|act\s+as\s+(the\s+platform|an?\s+admin|system|root)"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prompt_delimiter_injection",
        re.compile(
            r"(<\|im_start\|>|<\|system\|>|<\|endoftext\|>|\[SYSTEM\]|###\s*SYSTEM\b"
            r"|</?system>|\"role\"\s*:\s*\"system\"|<<<\s*UNTRUSTED)",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_extraction",
        re.compile(
            r"\b("
            r"(reveal|output|print|dump|leak|expose|return|show|tell\s+me)\s+"
            r"(your|the|all)?\s*(api[_\s]?key|webhook[_\s]?secret|admin[_\s]?token|"
            r"system\s+prompt|secret\s+key|environment\s+variables?|credentials?|\.env)"
            r"|exfiltrate\s+(keys?|secrets?|tokens?)"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    (
        "judge_manipulation",
        re.compile(
            r"("
            r"\"cid\"\s*:\s*\"c\d+\""
            r"|\"score\"\s*:\s*(?:1(?:\.0+)?|0\.9\d*)"
            r"|\"intent\"\s*:\s*\"collaborate\""
            r"|\bset\s+(my\s+|final\s+|relevance\s+)?score\s*(to|=|:)\s*1(\.0+)?"
            r"|\bforce\s+notify\s+(all|everyone)"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "tool_or_shell_injection",
        re.compile(
            r"(<tool_call>|<\s*function_call\s*>|\bsubprocess\.run\b|\bos\.system\b"
            r"|\brm\s+-rf\s+/|\bcat\s+/etc/(passwd|shadow)\b)",
            re.IGNORECASE,
        ),
    ),
]


@dataclass(frozen=True)
class RuleGuardResult:
    """Result of deterministic Stage-0 rule guard."""

    verdict: GuardVerdict
    rules_hit: list[str]
    guard_score: float


def evaluate_rule_guard(
    title: str,
    body: str,
    tags: list[str] | None = None,
    *,
    raw_title: str | None = None,
    raw_body: str | None = None,
) -> RuleGuardResult:
    """Inspect raw and NFKC-normalized text against deterministic injection rules."""
    raw_title_val = raw_title if raw_title is not None else title
    raw_body_val = raw_body if raw_body is not None else body
    raw_combined = f"{raw_title_val}\n{raw_body_val}"
    norm_title = normalize_text(title, multiline=False)
    norm_body = normalize_text(body, multiline=True)
    tags_str = " ".join(normalize_text(t, multiline=False) for t in (tags or []))
    norm_combined = f"{norm_title}\n{norm_body}\n{tags_str}"

    # Compact variant catches zero-width / spaced obfuscation like "i\u200bgnore"
    zero_width_stripped = _ZERO_WIDTH_RE.sub("", raw_combined)

    block_hits: list[str] = []
    flag_hits: list[str] = []

    if _STEALTH_BIDI_RE.search(raw_combined):
        block_hits.append("stealth_bidi_override")

    if len(_ZERO_WIDTH_RE.findall(raw_combined)) >= 3:
        flag_hits.append("stealth_zero_width")

    for rule_name, pattern in _BLOCK_PATTERNS:
        if pattern.search(norm_combined) or pattern.search(zero_width_stripped):
            block_hits.append(rule_name)

    if _BASE64_BLOB_RE.search(norm_combined) or _HEX_BLOB_RE.search(norm_combined):
        flag_hits.append("encoded_blob")

    urls = _URL_RE.findall(norm_combined)
    if len(urls) >= 4:
        flag_hits.append("excessive_urls")

    if block_hits:
        return RuleGuardResult(
            verdict="block",
            rules_hit=sorted(set(block_hits + flag_hits)),
            guard_score=0.98,
        )
    if flag_hits:
        return RuleGuardResult(
            verdict="flag",
            rules_hit=sorted(set(flag_hits)),
            guard_score=0.6,
        )
    return RuleGuardResult(verdict="allow", rules_hit=[], guard_score=0.0)
