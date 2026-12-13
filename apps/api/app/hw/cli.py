"""VoRa AI `hwq` CLI powered by the shared Hardware Desk engine (§13.8)."""

from __future__ import annotations

import argparse
import asyncio
import os
import uuid
from typing import cast

from app.core.config import get_settings
from app.hw.agent import HardwareDeskEngine
from app.hw.schemas import HwMode


async def _run_cli(args: argparse.Namespace) -> int:
    settings = get_settings()
    default_mode: HwMode = "live" if os.name == "posix" else "fixture"
    mode = cast(HwMode, args.mode or default_mode)
    profile = str(args.profile or settings.HW_FIXTURE_PROFILE_DEFAULT)
    provider = str(
        args.provider or ("fake" if settings.FAKE_PROVIDERS else settings.HW_LLM_PROVIDER)
    )
    engine = HardwareDeskEngine(settings)
    session_id = str(uuid.uuid4())

    if args.question:
        res = await engine.ask(
            session_id=session_id,
            question=args.question,
            mode=mode,
            profile=profile,
            provider_override=provider,
        )
        print(
            f"[VoRa hwq | mode={res.mode} profile={res.profile} "
            f"provider={res.provider} grounded={res.grounded}]"
        )
        for tr in res.tool_trace:
            print(f"  tool> {tr.tool} ({tr.status}, {tr.took_ms}ms, cached={tr.cached})")
        print(f"\n{res.answer}\n")
        return 0

    print(
        f"VoRa AI Hardware Desk CLI (mode={mode}, profile={profile}, provider={provider}). "
        "Type 'exit' or Ctrl-D to quit."
    )
    while True:
        try:
            q = input("hwq> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not q or q.lower() in {"exit", "quit", ":q"}:
            if q.lower() in {"exit", "quit", ":q"}:
                break
            continue
        res = await engine.ask(
            session_id=session_id,
            question=q,
            mode=mode,
            profile=profile,
            provider_override=provider,
        )
        for tr in res.tool_trace:
            print(f"  [tool] {tr.tool}: {tr.status} ({tr.took_ms}ms, cached={tr.cached})")
        print(f"\n{res.answer}\n")
    return 0


def main() -> int:
    """Entrypoint for `python -m app.hw.cli`."""
    parser = argparse.ArgumentParser(prog="hwq", description="VoRa AI Linux Hardware Q&A Assistant")
    parser.add_argument("--mode", choices=["live", "fixture"], default=None)
    parser.add_argument("--profile", default=None)
    parser.add_argument("--provider", choices=["groq", "ollama", "fake"], default=None)
    parser.add_argument("--question", default=None, help="Ask a single question and exit")
    parsed = parser.parse_args()
    return asyncio.run(_run_cli(parsed))


if __name__ == "__main__":
    raise SystemExit(main())
