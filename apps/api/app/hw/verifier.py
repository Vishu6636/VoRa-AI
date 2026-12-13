"""Anti-hallucination grounding verifier for Hardware Desk answers (§13.5 [P1])."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.hw.schemas import ToolExecutionResult

# Match measurement claims like "16 GB", "64 GiB", "8192 MiB", "5600 MT/s", "16 threads"
_MEASURE_CLAIM_RE = re.compile(
    r"\b([0-9]+(?:\.[0-9]+)?)\s*"
    r"(TB|TiB|GB|GiB|MB|MiB|KB|KiB|MHz|GHz|MT/s|Wh|°C|C\b|cores?\b|threads?\b|slots?\b)",
    re.IGNORECASE,
)
_GPU_MODEL_CLAIM_RE = re.compile(
    r"\b(RTX\s*\d{3,4}(?:\s*Ti|\s*SUPER)?|GTX\s*\d{3,4}|RX\s*\d{4}(?:\s*XT)?|"
    r"Radeon\s+[A-Za-z0-9]+|Iris\s+Xe|Arc\s+A\d{3}|Apple\s+M\d)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class GroundingResult:
    """Result of checking numeric/unit/model claims against executed tool JSON."""

    grounded: bool
    ungrounded_claims: list[str]


def _extract_all_numbers(obj: object, out: set[float]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        out.add(float(obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _extract_all_numbers(v, out)
            if k.endswith("_bytes") and isinstance(v, (int, float)) and v > 0:
                b = float(v)
                for div in (1024.0**2, 1024.0**3, 1024.0**4, 1000.0**2, 1000.0**3, 1000.0**4):
                    scaled = b / div
                    if scaled >= 0.5:
                        out.add(round(scaled, 2))
                        out.add(round(scaled, 1))
                        out.add(float(round(scaled)))
            elif k.endswith("_mib") and isinstance(v, (int, float)) and v > 0:
                mib = float(v)
                if mib / 1024.0 >= 0.5:
                    out.add(round(mib / 1024.0, 2))
                    out.add(round(mib / 1024.0, 1))
                    out.add(float(round(mib / 1024.0)))
            elif k.endswith("_mhz") and isinstance(v, (int, float)) and v > 0:
                mhz = float(v)
                if mhz / 1000.0 >= 0.1:
                    out.add(round(mhz / 1000.0, 2))
                    out.add(round(mhz / 1000.0, 1))
    elif isinstance(obj, list):
        for item in obj:
            _extract_all_numbers(item, out)


def _derive_slot_math_numbers(results: list[ToolExecutionResult], out: set[float]) -> None:
    """Allow simple subtraction/per-slot division from memory_slots and battery_power."""
    for res in results:
        if res.status != "ok" or not res.data:
            continue
        if res.tool == "battery_power":
            for bat in res.data.get("batteries", []) or []:
                full_wh = bat.get("energy_full_wh")
                design_wh = bat.get("energy_full_design_wh")
                if isinstance(full_wh, (int, float)) and isinstance(design_wh, (int, float)):
                    diff_wh = max(0.0, design_wh - full_wh)
                    out.add(round(diff_wh, 2))
                    out.add(round(diff_wh, 1))
                    out.add(float(round(diff_wh)))
            continue
        if res.tool != "memory_slots":
            continue
        max_b = res.data.get("max_capacity_bytes")
        inst_b = res.data.get("installed_bytes")
        total_slots = res.data.get("total_slots")
        if isinstance(max_b, (int, float)) and max_b > 0:
            max_gb = max_b / (1024**3)
            out.add(round(max_gb, 1))
            if isinstance(total_slots, int) and total_slots > 0:
                per_slot_gb = max_gb / total_slots
                out.add(round(per_slot_gb, 1))
                out.add(float(round(per_slot_gb)))
            if isinstance(inst_b, (int, float)):
                diff_gb = max(0.0, (max_b - inst_b) / (1024**3))
                out.add(round(diff_gb, 1))
                out.add(float(round(diff_gb)))


def _number_matches(claimed: float, evidence_nums: set[float]) -> bool:
    for ev in evidence_nums:
        if ev == 0.0:
            if abs(claimed) < 1e-6:
                return True
            continue
        tol = max(0.01, 0.03 * abs(ev)) if abs(ev) < 1.0 else max(0.25, 0.03 * abs(ev))
        if abs(ev - claimed) <= tol:
            return True
    return False


def verify_grounding(
    answer: str,
    tool_results: list[ToolExecutionResult],
) -> GroundingResult:
    """Verify every numeric/unit measurement and GPU model in answer exists in tool evidence."""
    ok_results = [r for r in tool_results if r.status == "ok" and r.data is not None]
    evidence_json = json.dumps([r.data for r in ok_results], ensure_ascii=True).lower()

    evidence_nums: set[float] = set()
    for r in ok_results:
        _extract_all_numbers(r.data, evidence_nums)
    _derive_slot_math_numbers(ok_results, evidence_nums)

    ungrounded: list[str] = []

    for match in _MEASURE_CLAIM_RE.finditer(answer):
        raw_num = float(match.group(1))
        unit = match.group(2).lower()
        claim_str = f"{match.group(1)} {match.group(2)}"

        candidates = [raw_num]
        if unit in ("tb", "tib"):
            candidates.extend([raw_num * 1000.0, raw_num * 1024.0])
        elif unit in ("gb", "gib"):
            candidates.append(raw_num * 1024.0)
            if raw_num >= 512.0:
                candidates.extend([raw_num / 1024.0, raw_num / 1000.0])
        elif unit in ("mb", "mib"):
            candidates.append(raw_num * 1024.0)
            if raw_num >= 512.0:
                candidates.append(raw_num / 1024.0)
        elif unit == "ghz":
            candidates.append(raw_num * 1000.0)
        elif unit == "mhz":
            candidates.append(raw_num / 1000.0)

        if (not ok_results or not any(_number_matches(c, evidence_nums) for c in candidates)) and (
            claim_str not in ungrounded
        ):
            ungrounded.append(claim_str)

    for g_match in _GPU_MODEL_CLAIM_RE.finditer(answer):
        model_tok = re.sub(r"\s+", " ", g_match.group(1)).strip()
        if model_tok.lower() not in evidence_json and model_tok not in ungrounded:
            ungrounded.append(model_tok)

    return GroundingResult(grounded=len(ungrounded) == 0, ungrounded_claims=ungrounded)
