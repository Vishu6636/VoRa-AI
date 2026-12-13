"""12-question Hardware Desk eval suite + follow-ups + anti-hallucination grounding tests."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.core.config import Settings
from app.hw.agent import HardwareDeskEngine
from app.hw.executor import execute_tool
from app.hw.schemas import ToolExecutionResult
from app.hw.verifier import verify_grounding


@pytest.mark.asyncio
async def test_grounding_verifier_catches_invented_numbers_and_allows_valid_units() -> None:
    """AC-M4-06: Verifier passes grounded conversions & catches hallucinated figures."""
    ms_res = await execute_tool("memory_slots", mode="fixture", profile="thinkpad-nvme")
    gd_res = await execute_tool("gpu_devices", mode="fixture", profile="thinkpad-nvme")
    nv_res = await execute_tool("gpu_nvidia", mode="fixture", profile="gaming-nvidia")

    ok_ans = (
        "You have 16 GB in 1 of 2 slots. The board supports up to 64 GB, "
        "so you can add a stick of up to 32 GB."
    )
    g1 = verify_grounding(ok_ans, [ms_res, gd_res])
    assert g1.grounded is True, f"Expected grounded, got {g1.ungrounded_claims}"

    # 8192 MiB converts cleanly to 8 GB VRAM
    g_vram = verify_grounding("Your NVIDIA RTX GPU has 8 GB VRAM (8192 MiB).", [nv_res])
    assert g_vram.grounded is True

    # Battery wear subtraction (52.5 Wh - 48.5 Wh = 4.0 Wh) is grounded
    bat_res = await execute_tool("battery_power", mode="fixture", profile="thinkpad-nvme")
    g_bat = verify_grounding(
        (
            "Battery health is 92.4% (48.5 Wh full vs 52.5 Wh design, "
            "4.0 Wh capacity loss, 82% charge)."
        ),
        [bat_res],
    )
    assert g_bat.grounded is True, f"Battery diff failed grounding: {g_bat.ungrounded_claims}"

    # Invented 128 GB max / RTX 4090 must fail grounding check
    hallucinated = "You have 32 GB RAM max 128 GB and an RTX 4090 GPU."
    g_bad = verify_grounding(hallucinated, [ms_res, gd_res])
    assert g_bad.grounded is False
    assert any("128 GB" in c or "RTX 4090" in c for c in g_bad.ungrounded_claims)


@pytest.mark.asyncio
async def test_followup_cache_and_llm_nudge_regeneration() -> None:
    """AC-M4-05, AC-M4-07: Follow-up resolves GPU via memory, 60s cache hits, nudge + regen work."""
    engine = HardwareDeskEngine(Settings(ENV="test", FAKE_PROVIDERS=True, HW_MODE="fixture"))
    sid = str(uuid.uuid4())

    r1 = await engine.ask(
        session_id=sid,
        question="Can I add more RAM?",
        mode="fixture",
        profile="thinkpad-nvme",
    )
    assert "16 GB" in r1.answer and "64 GB" in r1.answer
    assert r1.grounded is True

    # Cached follow-up within 60s reuses memory_slots without hitting disk again
    r1_again = await engine.ask(
        session_id=sid,
        question="Remind me how much memory and slots I have?",
        mode="fixture",
        profile="thinkpad-nvme",
    )
    assert any(t.cached for t in r1_again.tool_trace)

    # Component switch follow-up ("and what about the GPU?")
    r2 = await engine.ask(
        session_id=sid,
        question="and what about the GPU?",
        mode="fixture",
        profile="thinkpad-nvme",
    )
    assert any(t.tool == "gpu_devices" for t in r2.tool_trace)
    assert "Phoenix1" in r2.answer or "Radeon" in r2.answer or "integrated" in r2.answer.lower()

    # Mock LLM loop: Round 1 returns no tool call -> nudge injected -> calls memory_usage ->
    # Draft invents 256 GB -> Grounding fails -> 1 regeneration succeeds!
    live_cfg = Settings(
        ENV="production",
        FAKE_PROVIDERS=False,
        HW_MODE="fixture",
        HW_LLM_PROVIDER="groq",
        GROQ_API_KEY="placeholder-ci-value",
    )
    live_engine = HardwareDeskEngine(live_cfg)
    mock_responses = [
        # Round 1: tries answering without calling a tool -> triggers nudge!
        {"content": "Probably 16 GB RAM.", "tool_calls": []},
        # Round 2: calls memory_usage
        {
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "memory_usage", "arguments": "{}"},
                }
            ],
        },
        # Round 3: hallucinated 256 GB figure -> fails grounding check!
        {"content": "You have 256 GB RAM installed.", "tool_calls": []},
        # Regen round: strictly grounded figure
        {"content": "You have 16 GB of system RAM installed.", "tool_calls": []},
    ]
    with patch.object(
        live_engine, "_call_chat_llm", new=AsyncMock(side_effect=mock_responses)
    ) as mocked_llm:
        res = await live_engine.ask(
            session_id=str(uuid.uuid4()),
            question="How much RAM do I have?",
            mode="fixture",
            profile="thinkpad-nvme",
        )
        assert mocked_llm.await_count == 4
        assert res.grounded is True
        assert "16 GB" in res.answer


# 12-question evaluation suite across all 3 profiles (AC-M4-11)
TWELVE_QUESTION_SUITE: list[tuple[str, str, list[str]]] = [
    ("thinkpad-nvme", "How much RAM do I have?", ["16 GB"]),
    (
        "thinkpad-nvme",
        "Can I add more RAM, and how much?",
        ["16 GB", "1 of 2 slots", "64 GB", "32 GB"],
    ),
    ("thinkpad-nvme", "Is my SSD NVMe?", ["NVMe", "512 GB", "Samsung"]),
    (
        "thinkpad-nvme",
        "How many CPU cores and threads do I have?",
        ["Ryzen 7", "8 cores", "16 threads"],
    ),
    ("thinkpad-nvme", "What GPU do I have?", ["integrated", "Phoenix1"]),
    ("thinkpad-nvme", "How is my battery health?", ["82%", "92.4%"]),
    ("thinkpad-nvme", "How much free disk space is left on /?", ["GB used"]),
    (
        "gaming-nvidia",
        "What discrete GPU and VRAM do I have?",
        ["RTX 4070", "8192 MiB", "8 GB"],
    ),
    (
        "gaming-nvidia",
        "Can I upgrade my RAM without replacing sticks?",
        ["32 GB", "2 of 2 slots", "0 free slots"],
    ),
    ("gaming-nvidia", "What storage drives are installed?", ["NVME", "SSD", "1 TB", "2 TB"]),
    (
        "minimal-vm",
        "Can I add more RAM, and how many slots are free?",
        ["4 GB", "cannot determine"],
    ),
    ("minimal-vm", "What GPU and battery does this machine have?", ["cannot determine"]),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("profile", "question", "expected_substrings"), TWELVE_QUESTION_SUITE)
async def test_12_question_eval_suite(
    profile: str,
    question: str,
    expected_substrings: list[str],
) -> None:
    """AC-M4-11: Every eval question returns grounded facts or 'cannot determine'."""
    engine = HardwareDeskEngine(Settings(ENV="test", FAKE_PROVIDERS=True, HW_MODE="fixture"))
    res = await engine.ask(
        session_id=f"eval-{profile}-{abs(hash(question))}",
        question=question,
        mode="fixture",
        profile=profile,
    )
    assert res.grounded is True, f"Ungrounded on ({profile}) {question}: {res.ungrounded_claims}"
    assert res.simulated is True
    assert len(res.tool_trace) >= 1
    lower_ans = res.answer.lower()
    for needle in expected_substrings:
        assert needle.lower() in lower_ans, (
            f"Missing '{needle}' for ({profile}) '{question}'. Got: {res.answer}"
        )


def test_tool_execution_result_model_integrity() -> None:
    """Sanity check normalized tool result shape."""
    tr = ToolExecutionResult(
        tool="os_kernel",
        status="ok",
        data={"kernel": "6.8.0"},
        source="uname",
        took_ms=1,
    )
    assert tr.status == "ok"
