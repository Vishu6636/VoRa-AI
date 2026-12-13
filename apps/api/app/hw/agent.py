"""Shared Hardware Desk conversation engine (≤4 tool rounds, 8-turn memory, 60s cache)."""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
import structlog

from app.core.config import Settings, get_settings
from app.hw.executor import execute_tool
from app.hw.redactor import redact_for_cloud
from app.hw.registry import (
    DiscoveredCapability,
    build_openai_tool_schemas,
    discover_capabilities,
)
from app.hw.schemas import HwChatResponse, HwMode, HwToolTraceEntry, ToolExecutionResult
from app.hw.verifier import verify_grounding
from app.workers.queue import get_queue_runtime

logger = structlog.get_logger(__name__)

_CACHE_TTL_S = 60.0
_MAX_TURNS = 8
_MAX_ROUNDS = 4

_HW_SYSTEM_PROMPT = (
    "You are VoRa AI's helpful, strictly factual Linux Hardware Desk assistant. "
    "Answer the user's question directly and clearly using ONLY facts present in tool JSON outputs "
    "(for example, battery health %, charge %, cycle count, status, and Wh capacity when present). "
    "NEVER infer hardware specs, max RAM capacity, VRAM, or upgrade limits from model names or "
    "outside knowledge. ONLY say you cannot determine something if a tool failed with "
    "'permission_denied', 'missing_binary', or 'unsupported', or if the specific information "
    "the user asked for is missing from the tool output. Never add unrequested disclaimers about "
    "other fields, keep answers concise, include exact units, and use plain text without '**'."
)


@dataclass
class CachedToolFact:
    """Cached tool execution entry with monotonic insertion timestamp."""

    result: ToolExecutionResult
    fetched_at: float


@dataclass
class SessionMemoryState:
    """In-memory session context (60s facts cache + recent turn topics)."""

    facts_cache: dict[str, CachedToolFact] = field(default_factory=dict)
    recent_turns: list[dict[str, str]] = field(default_factory=list)


_SESSION_STATES: dict[str, SessionMemoryState] = {}


def get_session_memory(session_id: str) -> SessionMemoryState:
    """Return mutable facts cache + turn window for a session."""
    state = _SESSION_STATES.get(session_id)
    if state is None:
        state = SessionMemoryState()
        _SESSION_STATES[session_id] = state
    return state


def clear_session_memory(session_id: str) -> None:
    """Drop cached facts for a deleted or reset session."""
    _SESSION_STATES.pop(session_id, None)


def _effective_provider(
    *,
    requested_provider: str | None,
    settings: Settings,
) -> Literal["groq", "ollama", "fake"]:
    if settings.FAKE_PROVIDERS or (
        requested_provider == "fake"
    ):
        return "fake"
    chosen = (requested_provider or settings.HW_LLM_PROVIDER).lower()
    if chosen == "ollama":
        return "ollama"
    if not settings.GROQ_API_KEY.strip():
        return "fake"
    return "groq"


def _select_tools_for_question(
    question: str,
    recent_turns: list[dict[str, str]],
    caps: dict[str, DiscoveredCapability],
) -> list[str]:
    """Deterministic intent-to-tool planner used by FAKE_PROVIDERS and follow-up fallback."""
    q = question.lower()
    prev_ctx = " ".join(t["content"].lower() for t in recent_turns[-4:])
    is_followup = q.startswith(("and ", "what about", "how about", "also ", "which "))

    selected: list[str] = []

    def _add(name: str) -> None:
        if name in caps and caps[name].available and name not in selected:
            selected.append(name)

    if any(k in q for k in ("ram", "memory", "dimm", "slot", "upgrade")):
        _add("memory_usage")
        _add("memory_slots")
    if any(
        k in q
        for k in (
            "nvme",
            "ssd",
            "hdd",
            "disk",
            "storage",
            "drive",
            "partition",
            "space",
            "df",
            "mount",
        )
    ):
        _add("storage_devices")
        _add("filesystem_usage")
    if any(k in q for k in ("gpu", "graphics", "vram", "nvidia", "cuda", "video")):
        _add("gpu_devices")
        _add("gpu_nvidia")
    if any(
        k in q
        for k in ("cpu", "processor", "core", "thread", "mhz", "virtualization", "vt-x", "amd-v")
    ):
        _add("cpu_summary")
    if any(k in q for k in ("battery", "charge", "cycle", "power", "health")):
        _add("battery_power")
    if any(k in q for k in ("os", "distro", "ubuntu", "fedora", "debian", "kernel", "linux")):
        _add("os_kernel")
    if any(
        k in q
        for k in (
            "model",
            "laptop",
            "motherboard",
            "bios",
            "vendor",
            "chassis",
            "machine",
            "hardware",
            "spec",
            "overview",
        )
    ):
        _add("system_identity")
        _add("cpu_summary")
        _add("memory_usage")
    if any(k in q for k in ("network", "wifi", "ethernet", "interface", "nic", "adapter")):
        _add("network_adapters")
    if "usb" in q:
        _add("usb_devices")
    if any(k in q for k in ("temp", "thermal", "heat", "hot", "celsius")):
        _add("thermal_sensors")

    if not selected:
        if is_followup and "gpu" in q:
            _add("gpu_devices")
            _add("gpu_nvidia")
        elif is_followup and ("ram" in prev_ctx or "memory" in prev_ctx):
            _add("memory_usage")
            _add("memory_slots")
        else:
            _add("system_identity")
            _add("cpu_summary")
            _add("memory_usage")
            _add("storage_devices")
            _add("gpu_devices")

    return selected


def _synthesize_grounded_answer(
    question: str,
    results: list[ToolExecutionResult],
) -> str:
    """Compose a strictly tool-grounded natural-language answer (used in fake/fallback mode)."""
    by_tool = {r.tool: r for r in results}
    q = question.lower()
    parts: list[str] = []

    if "memory_slots" in by_tool or "memory_usage" in by_tool:
        mu = by_tool.get("memory_usage")
        ms = by_tool.get("memory_slots")
        if ms is not None and ms.status == "permission_denied":
            if mu is not None and mu.status == "ok" and mu.data:
                parts.append(
                    f"Total system RAM is {mu.data['total_human']} "
                    f"({mu.data['available_human']} available), "
                    f"with {mu.data['swap_total_human']} swap."
                )
            parts.append(
                "I cannot determine the RAM slot count, installed DIMMs, or maximum motherboard "
                f"capacity because memory_slots returned permission_denied ({ms.hint})."
            )
        elif ms is not None and ms.status == "ok" and ms.data:
            d = ms.data
            max_cap = d.get("max_capacity_human") or "unknown max capacity"
            used = d["used_slots"]
            total = d["total_slots"]
            free = d["free_slots"]
            inst = d["installed_human"]
            per_slot_gb: int | None = None
            if d.get("max_capacity_bytes") and total > 0:
                per_slot_gb = round((d["max_capacity_bytes"] / total) / (1024**3))
            if free > 0 and per_slot_gb:
                parts.append(
                    f"You have {inst} installed in {used} of {total} slots ({free} free slot). "
                    f"The board supports up to {max_cap}, "
                    f"so you can add up to a {per_slot_gb} GB module."
                )
            elif free == 0:
                parts.append(
                    f"You have {inst} installed using {used} of {total} slots "
                    f"(0 free slots remaining); board maximum capacity is {max_cap}."
                )
        elif mu is not None and mu.status == "ok" and mu.data:
            parts.append(
                f"System memory is {mu.data['total_human']} total "
                f"({mu.data['available_human']} available)."
            )

    if "gpu_devices" in by_tool or "gpu_nvidia" in by_tool:
        gd = by_tool.get("gpu_devices")
        gn = by_tool.get("gpu_nvidia")
        if gn is not None and gn.status == "ok" and gn.data and gn.data.get("gpus"):
            g = gn.data["gpus"][0]
            parts.append(
                f"Discrete GPU detected: {g['name']} with {g['vram_mib']} MiB "
                f"({g['vram_human']}) VRAM on driver {g['driver_version']}."
            )
        elif gd is not None and gd.status == "ok" and gd.data:
            gpus = gd.data.get("gpus") or []
            if not gpus:
                parts.append(
                    "No graphics/GPU controller was detected on the PCI bus (cannot determine GPU)."
                )
            else:
                descs = [f"{g['vendor']} {g['model']}" for g in gpus]
                kind_note = (
                    "integrated GPU (no NVIDIA dGPU detected)"
                    if not any(g["is_discrete"] for g in gpus)
                    else "GPU detected"
                )
                parts.append(f"Detected {kind_note}: {'; '.join(descs)}.")

    if "storage_devices" in by_tool or "filesystem_usage" in by_tool:
        sd = by_tool.get("storage_devices")
        fu = by_tool.get("filesystem_usage")
        if sd is not None and sd.status == "ok" and sd.data:
            devs = sd.data.get("devices") or []
            desc_list = [
                (
                    f"{dv['name']} ({dv['kind'].upper()}, {dv['size_human']}, "
                    f"{dv.get('model') or 'no model'})"
                )
                for dv in devs
            ]
            parts.append("Storage devices: " + "; ".join(desc_list) + ".")
        if fu is not None and fu.status == "ok" and fu.data and any(
            k in q
            for k in ("space", "avail", "free", "used", "partition", "filesystem", "df", "mount")
        ):
            fss = fu.data.get("filesystems") or []
            fs_strs = [
                f"{f['mount']}: {f['used_human']} used / {f['avail_human']} free ({f['use_pct']})"
                for f in fss
            ]
            parts.append("Filesystems: " + "; ".join(fs_strs) + ".")

    if "cpu_summary" in by_tool:
        cs = by_tool["cpu_summary"]
        if cs.status == "ok" and cs.data:
            d = cs.data
            parts.append(
                f"CPU: {d['model']} ({d['total_cores']} cores / {d['logical_cpus']} threads, "
                f"{d['architecture']}"
                + (f", max {d['max_mhz']} MHz" if d.get("max_mhz") else "")
                + (f", virtualization {d['virtualization']}" if d.get("virtualization") else "")
                + ")."
            )

    if "system_identity" in by_tool:
        si = by_tool["system_identity"]
        if si.status == "ok" and si.data:
            d = si.data
            parts.append(
                f"Machine: {d['sys_vendor']} {d['product_name']} (BIOS {d['bios_version']})."
            )

    if "os_kernel" in by_tool:
        ok_res = by_tool["os_kernel"]
        if ok_res.status == "ok" and ok_res.data:
            d = ok_res.data
            parts.append(f"OS & Kernel: {d['distro']}, Linux {d['kernel']} ({d['architecture']}).")

    if "battery_power" in by_tool:
        bp = by_tool["battery_power"]
        if bp.status != "ok":
            parts.append(f"Cannot determine battery status ({bp.status}: {bp.hint}).")
        elif bp.data and bp.data.get("batteries"):
            b = bp.data["batteries"][0]
            parts.append(
                f"Battery {b['name']}: {b['capacity_pct']}% ({b['status']}), "
                f"health {b.get('health_pct')}% "
                f"({b['energy_full_wh']}/{b['energy_full_design_wh']} Wh, "
                f"{b.get('cycle_count')} cycles)."
            )

    if "network_adapters" in by_tool:
        na = by_tool["network_adapters"]
        if na.status == "ok" and na.data:
            names = [f"{a['name']} ({a['state']})" for a in na.data.get("adapters") or []]
            parts.append("Network adapters (MACs redacted): " + ", ".join(names) + ".")

    if "usb_devices" in by_tool:
        ud = by_tool["usb_devices"]
        if ud.status != "ok":
            parts.append(f"Cannot determine USB devices ({ud.status}: {ud.hint}).")
        elif ud.data:
            devs = [f"{u['usb_id']} {u['description']}" for u in ud.data.get("devices") or []]
            parts.append(f"USB devices ({len(devs)}): " + "; ".join(devs[:4]) + ".")

    if "thermal_sensors" in by_tool:
        ts = by_tool["thermal_sensors"]
        if ts.status == "ok" and ts.data:
            zs = ts.data.get("zones") or []
            if not zs:
                parts.append(
                    "Cannot determine thermal temperatures "
                    "(no thermal zones exposed on this system)."
                )
            else:
                parts.append(
                    "Thermal sensors: "
                    + ", ".join(f"{z['sensor_type']} {z['temp_c']} C" for z in zs)
                    + "."
                )

    # Check if user asked for battery/nvidia when missing from registry capabilities
    if not parts:
        return (
            "I cannot determine that hardware detail because no matching inspection tool is "
            "available in this environment."
        )
    if any(k in q for k in ("battery", "charge", "cycle")) and "battery_power" not in by_tool:
        parts.append(
            "Cannot determine battery health because no battery sensor is present on this profile."
        )

    return " ".join(parts)


class HardwareDeskEngine:
    """Shared Hardware Desk engine used by FastAPI endpoints and `hwq` CLI."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    async def _run_tool_cached(
        self,
        tool_name: str,
        args: dict[str, Any] | None,
        *,
        mem: SessionMemoryState,
        caps: dict[str, DiscoveredCapability],
        mode: HwMode,
        profile: str,
    ) -> tuple[ToolExecutionResult, bool]:
        now_m = time.monotonic()
        if not args:
            cached = mem.facts_cache.get(tool_name)
            if cached is not None and (now_m - cached.fetched_at) <= _CACHE_TTL_S:
                return cached.result, True

        res = await execute_tool(
            tool_name,
            args=args,
            capabilities=caps,
            mode=mode,
            profile=profile,
            settings=self._settings,
        )
        if not args and res.status in ("ok", "permission_denied", "unsupported"):
            mem.facts_cache[tool_name] = CachedToolFact(result=res, fetched_at=now_m)
        return res, False

    async def _call_chat_llm(
        self,
        *,
        provider: Literal["groq", "ollama"],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if provider == "ollama":
            url = f"{self._settings.OLLAMA_URL.rstrip('/')}/api/chat"
            payload: dict[str, Any] = {
                "model": self._settings.OLLAMA_MODEL,
                "messages": messages,
                "tools": tools,
                "stream": False,
                "options": {"temperature": 0},
            }
            async with httpx.AsyncClient(timeout=30.0) as client:
                r = await client.post(url, json=payload)
                r.raise_for_status()
                data = r.json()
            msg = data.get("message") or {}
            return {
                "content": msg.get("content") or "",
                "tool_calls": [
                    {
                        "id": f"call_{idx}",
                        "type": "function",
                        "function": {
                            "name": tc["function"]["name"],
                            "arguments": (
                                json.dumps(tc["function"]["arguments"])
                                if isinstance(tc["function"].get("arguments"), dict)
                                else str(tc["function"].get("arguments") or "{}")
                            ),
                        },
                    }
                    for idx, tc in enumerate(msg.get("tool_calls") or [])
                    if isinstance(tc, dict) and isinstance(tc.get("function"), dict)
                ],
            }

        # Cloud Groq OpenAI-compatible tool call
        get_queue_runtime().note_llm_call()
        api_key = self._settings.GROQ_API_KEY.strip()
        url = "https://api.groq.com/openai/v1/chat/completions"
        payload = {
            "model": self._settings.LLM_MODEL_HW,
            "temperature": 0,
            "max_tokens": 900,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
        }
        if self._settings.LLM_MODEL_HW.startswith("openai/gpt-oss-"):
            payload["reasoning_effort"] = "low"
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
            r.raise_for_status()
            choice = r.json()["choices"][0]["message"]
        return {
            "content": choice.get("content") or "",
            "tool_calls": choice.get("tool_calls") or [],
        }

    async def ask(
        self,
        *,
        session_id: str,
        question: str,
        mode: HwMode | None = None,
        profile: str | None = None,
        provider_override: str | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> HwChatResponse:
        """Process one user hardware question using ≤4 tool rounds + grounding verifier."""
        eff_mode: HwMode = mode or self._settings.HW_MODE
        eff_profile = profile or self._settings.HW_FIXTURE_PROFILE_DEFAULT
        eff_provider = _effective_provider(
            requested_provider=provider_override, settings=self._settings
        )
        caps = discover_capabilities(
            mode=eff_mode, profile=eff_profile, settings=self._settings
        )
        mem = get_session_memory(session_id)
        if history is not None:
            mem.recent_turns = list(history[-(_MAX_TURNS * 2) :])

        traces: list[HwToolTraceEntry] = []
        used_results: list[ToolExecutionResult] = []
        answer = ""

        # Deterministic mode (tests / CI / offline fallback)
        if eff_provider == "fake":
            planned = _select_tools_for_question(question, mem.recent_turns, caps)
            for tname in planned:
                res, was_cached = await self._run_tool_cached(
                    tname,
                    None,
                    mem=mem,
                    caps=caps,
                    mode=eff_mode,
                    profile=eff_profile,
                )
                used_results.append(res)
                traces.append(
                    HwToolTraceEntry(
                        tool=res.tool,
                        status=res.status,
                        source=res.source,
                        took_ms=res.took_ms,
                        cached=was_cached,
                        data=res.data,
                        hint=res.hint,
                    )
                )
            answer = _synthesize_grounded_answer(question, used_results)
        else:
            tool_schemas = build_openai_tool_schemas(caps)
            convo: list[dict[str, Any]] = [{"role": "system", "content": _HW_SYSTEM_PROMPT}]
            for turn in mem.recent_turns[-(_MAX_TURNS * 2) :]:
                convo.append({"role": turn["role"], "content": turn["content"]})

            # Include fresh cached tool facts summary so follow-ups reuse cache naturally
            now_m = time.monotonic()
            fresh_cached = [
                f.result
                for f in mem.facts_cache.values()
                if (now_m - f.fetched_at) <= _CACHE_TTL_S and f.result.status == "ok"
            ]
            convo.append({"role": "user", "content": question})

            nudged = False
            for _round_idx in range(_MAX_ROUNDS):
                try:
                    llm_msg = await self._call_chat_llm(
                        provider=eff_provider,
                        messages=convo,
                        tools=tool_schemas,
                    )
                except Exception as exc:
                    logger.warning("hw_llm_fallback_to_deterministic", error=str(exc))
                    planned = _select_tools_for_question(question, mem.recent_turns, caps)
                    for tname in planned:
                        res, was_cached = await self._run_tool_cached(
                            tname,
                            None,
                            mem=mem,
                            caps=caps,
                            mode=eff_mode,
                            profile=eff_profile,
                        )
                        used_results.append(res)
                        traces.append(
                            HwToolTraceEntry(
                                tool=res.tool,
                                status=res.status,
                                source=res.source,
                                took_ms=res.took_ms,
                                cached=was_cached,
                                data=res.data,
                                hint=res.hint,
                            )
                        )
                    answer = _synthesize_grounded_answer(question, used_results)
                    break

                tcalls = llm_msg.get("tool_calls") or []
                if tcalls:
                    convo.append(
                        {
                            "role": "assistant",
                            "content": llm_msg.get("content") or "",
                            "tool_calls": tcalls,
                        }
                    )
                    for tc in tcalls:
                        fn = tc.get("function") or {}
                        tname = str(fn.get("name") or "")
                        raw_args = fn.get("arguments") or "{}"
                        try:
                            parsed_args = (
                                json.loads(raw_args)
                                if isinstance(raw_args, str)
                                else dict(raw_args)
                            )
                        except Exception:
                            parsed_args = {"_malformed": raw_args}

                        res, was_cached = await self._run_tool_cached(
                            tname,
                            parsed_args if isinstance(parsed_args, dict) else {},
                            mem=mem,
                            caps=caps,
                            mode=eff_mode,
                            profile=eff_profile,
                        )
                        used_results.append(res)
                        traces.append(
                            HwToolTraceEntry(
                                tool=res.tool,
                                status=res.status,
                                source=res.source,
                                took_ms=res.took_ms,
                                cached=was_cached,
                                data=res.data,
                                hint=res.hint,
                            )
                        )
                        payload_dict = res.model_dump(mode="json")
                        if eff_provider == "groq":
                            payload_dict = redact_for_cloud(payload_dict)
                        convo.append(
                            {
                                "role": "tool",
                                "tool_call_id": str(tc.get("id") or tname),
                                "name": tname,
                                "content": json.dumps(payload_dict, ensure_ascii=True),
                            }
                        )
                    continue

                # No tool calls emitted yet
                if not used_results and not fresh_cached and not nudged:
                    nudged = True
                    convo.append(
                        {
                            "role": "user",
                            "content": (
                                "You MUST call at least one hardware inspection tool to verify "
                                "facts before answering. Never guess hardware specs."
                            ),
                        }
                    )
                    continue

                answer = str(llm_msg.get("content") or "").strip()
                break

            if not answer:
                # Reached max rounds without final text -> run one final summary or fallback
                answer = _synthesize_grounded_answer(
                    question, used_results or fresh_cached
                )

        # Anti-hallucination grounding check (+ 1 regeneration on failure per §13.5)
        all_evidence = used_results + [
            f.result
            for f in mem.facts_cache.values()
            if (time.monotonic() - f.fetched_at) <= _CACHE_TTL_S
        ]
        ground = verify_grounding(answer, all_evidence)
        if not ground.grounded and eff_provider != "fake":
            try:
                redacted_ev = redact_for_cloud(
                    [r.model_dump(mode="json") for r in all_evidence]
                )
                regen_msg = await self._call_chat_llm(
                    provider=eff_provider,
                    messages=[
                        {"role": "system", "content": _HW_SYSTEM_PROMPT},
                        {
                            "role": "user",
                            "content": (
                                f"Question: {question}\n"
                                "Your previous draft contained unverified claims: "
                                f"{ground.ungrounded_claims}.\n"
                                f"Verified tool JSON: {json.dumps(redacted_ev)}\n"
                                "Rewrite concisely using ONLY verified numbers and facts already "
                                "present in the tool JSON above, without markdown '**' or "
                                "unsolicited disclaimers. State you cannot determine only if the "
                                "tool itself failed or lacks the requested measurement."
                            ),
                        },
                    ],
                    tools=[],
                )
                candidate_ans = str(regen_msg.get("content") or "").strip()
                if candidate_ans:
                    answer = candidate_ans
                    ground = verify_grounding(answer, all_evidence)
            except Exception as exc:
                logger.warning("hw_grounding_regen_failed", error=str(exc))

        if not ground.grounded:
            answer = (
                f"{answer}\n\n[Grounding warning: unverified claims detected: "
                f"{', '.join(ground.ungrounded_claims)}]"
            )

        mem.recent_turns.append({"role": "user", "content": question})
        mem.recent_turns.append({"role": "assistant", "content": answer})
        mem.recent_turns = mem.recent_turns[-(_MAX_TURNS * 2) :]

        sid = (
            uuid.UUID(session_id)
            if re.match(r"^[0-9a-fA-F-]{36}$", session_id)
            else uuid.uuid4()
        )

        return HwChatResponse(
            session_id=sid,
            answer=answer,
            grounded=ground.grounded,
            ungrounded_claims=ground.ungrounded_claims,
            tool_trace=traces,
            mode=eff_mode,
            profile=eff_profile,
            simulated=(eff_mode == "fixture"),
            provider=eff_provider,
        )


async def run_one_shot_cli_question(
    *,
    question: str,
    mode: HwMode,
    profile: str,
    provider: str,
) -> HwChatResponse:
    """Helper used by CLI and integration tests to run a single question via shared engine."""
    engine = HardwareDeskEngine()
    return await engine.ask(
        session_id="cli-session",
        question=question,
        mode=mode,
        profile=profile,
        provider_override=provider,
    )
