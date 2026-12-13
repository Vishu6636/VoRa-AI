"""Safe read-only subprocess and fixture hardware tool executor (§13.2 / §13.4)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.hw.registry import (
    TOOL_REGISTRY,
    DiscoveredCapability,
    ToolSpec,
    discover_capabilities,
    get_fixtures_root,
)
from app.hw.schemas import HwMode, ToolExecutionResult, ToolStatus

_MAX_OUTPUT_BYTES = 262_144  # 256 KB cap per §13.2
_SAFE_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}


def _read_capped_file(path: Path) -> str:
    with path.open("rb") as fh:
        raw = fh.read(_MAX_OUTPUT_BYTES)
    return raw.decode("utf-8", errors="ignore")


def _read_live_file_source(spec: ToolSpec) -> tuple[str | None, ToolStatus | None, str | None]:
    """Read fixed Linux kernel/sysfs files directly without invoking a shell."""
    if spec.name == "memory_usage":
        p = Path("/proc/meminfo")
        if not p.exists():
            return None, "missing_binary", "/proc/meminfo not found"
        return _read_capped_file(p), None, None

    if spec.name == "system_identity":
        dmi_dir = Path("/sys/class/dmi/id")
        if not dmi_dir.exists():
            return None, "unsupported", "/sys/class/dmi/id not available"
        fields: dict[str, str] = {}
        # Never read product_serial, board_serial, or product_uuid (§13.1)
        for fname in ("sys_vendor", "product_name", "bios_version", "bios_date", "chassis_type"):
            fp = dmi_dir / fname
            if fp.exists():
                try:
                    fields[fname] = _read_capped_file(fp).strip()
                except PermissionError:
                    return None, "permission_denied", f"Permission denied reading {fp}"
        return json.dumps(fields), None, None

    if spec.name == "battery_power":
        ps = Path("/sys/class/power_supply")
        bats = sorted(ps.glob("BAT*")) if ps.exists() else []
        if not bats:
            return None, "unsupported", "No laptop battery device detected"
        out: list[dict[str, Any]] = []
        for bat in bats:
            def _rf(fname: str, bat_dir: Path = bat) -> str | None:
                f = bat_dir / fname
                return _read_capped_file(f).strip() if f.exists() else None

            ef = _rf("energy_full")
            ed = _rf("energy_full_design")
            cap = _rf("capacity")
            cyc = _rf("cycle_count")
            out.append(
                {
                    "name": bat.name,
                    "status": _rf("status") or "Unknown",
                    "capacity_pct": int(cap) if cap and cap.isdigit() else None,
                    "energy_full_wh": round(int(ef) / 1e6, 2) if ef and ef.isdigit() else None,
                    "energy_full_design_wh": (
                        round(int(ed) / 1e6, 2) if ed and ed.isdigit() else None
                    ),
                    "cycle_count": int(cyc) if cyc and cyc.isdigit() else None,
                }
            )
        return json.dumps(out), None, None

    if spec.name == "thermal_sensors":
        th = Path("/sys/class/thermal")
        zones: list[dict[str, Any]] = []
        if th.exists():
            for z in sorted(th.glob("thermal_zone*")):
                t_file, v_file = z / "type", z / "temp"
                if t_file.exists() and v_file.exists():
                    raw_t = _read_capped_file(v_file).strip()
                    if raw_t.lstrip("-").isdigit():
                        zones.append(
                            {
                                "zone": z.name,
                                "type": _read_capped_file(t_file).strip(),
                                "temp_millic": int(raw_t),
                            }
                        )
        return json.dumps(zones), None, None

    return None, "unsupported", f"Unsupported file-read tool '{spec.name}'"


def _read_fixture_raw(
    spec: ToolSpec, prof_dir: Path
) -> tuple[str | None, ToolStatus | None, str | None]:
    """Load recorded fixture text cleanly for the requested tool and profile."""
    if spec.name == "memory_slots":
        txt_file = prof_dir / "dmidecode.txt"
        denied_file = prof_dir / "dmidecode.denied"
        if txt_file.exists():
            return _read_capped_file(txt_file), None, None
        if denied_file.exists():
            msg = _read_capped_file(denied_file).strip()
            return (
                None,
                "permission_denied",
                "Root privileges required for dmidecode "
                "(run scripts/install_sudoers.sh and set HW_SUDO_ENABLED=1)"
                if "__PERMISSION_DENIED__" in msg
                else msg,
            )
        return None, "missing_binary", "dmidecode not present in profile"

    if spec.name == "os_kernel":
        rel_f = prof_dir / "os_release.txt"
        un_f = prof_dir / "uname.txt"
        if not rel_f.exists() and not un_f.exists():
            return None, "unsupported", "OS metadata fixture absent"
        parts = []
        if rel_f.exists():
            parts.append(_read_capped_file(rel_f).strip())
        if un_f.exists():
            parts.append(_read_capped_file(un_f).strip())
        return "\n".join(parts), None, None

    for fname in spec.fixture_files:
        fp = prof_dir / fname
        if fp.exists():
            return _read_capped_file(fp), None, None
    for fname in spec.fallback_fixture_files:
        fp = prof_dir / fname
        if fp.exists():
            return _read_capped_file(fp), None, None

    return (
        None,
        "missing_binary",
        f"No fixture output for '{spec.name}' in profile '{prof_dir.name}'",
    )


def _run_subprocess_sync(
    argv: list[str],
    *,
    timeout_s: int,
    runner: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
) -> subprocess.CompletedProcess[bytes]:
    return runner(
        argv,
        shell=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        cwd="/" if os.name == "posix" else None,
        timeout=timeout_s,
        env=dict(_SAFE_ENV),
    )


async def execute_tool(
    tool_name: str,
    args: dict[str, Any] | None = None,
    *,
    capabilities: dict[str, DiscoveredCapability] | None = None,
    mode: HwMode | None = None,
    profile: str | None = None,
    settings: Settings | None = None,
    subprocess_runner: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
) -> ToolExecutionResult:
    """Validate and execute one allow-listed hardware tool, returning normalized JSON."""
    t0 = time.perf_counter()
    cfg = settings or get_settings()
    eff_mode: HwMode = mode or cfg.HW_MODE
    eff_profile = profile or cfg.HW_FIXTURE_PROFILE_DEFAULT

    spec = TOOL_REGISTRY.get(tool_name)
    if spec is None:
        return ToolExecutionResult(
            tool=tool_name,
            status="unsupported",
            data=None,
            source="registry",
            took_ms=int((time.perf_counter() - t0) * 1000),
            hint=f"Unknown or non-allow-listed tool '{tool_name}'",
        )

    # Reject unexpected or hostile arguments cleanly via extra="forbid"
    try:
        spec.args_schema.model_validate(args or {})
    except ValidationError as exc:
        return ToolExecutionResult(
            tool=tool_name,
            status="unsupported",
            data=None,
            source=spec.source_label,
            took_ms=int((time.perf_counter() - t0) * 1000),
            hint=f"Invalid tool arguments rejected: {exc.errors()[0]['msg']}",
        )

    caps = capabilities or discover_capabilities(
        mode=eff_mode, profile=eff_profile, settings=cfg
    )
    cap = caps.get(tool_name)
    if cap is None or not cap.available:
        return ToolExecutionResult(
            tool=tool_name,
            status="missing_binary",
            data=None,
            source=spec.source_label,
            took_ms=int((time.perf_counter() - t0) * 1000),
            hint=(cap.reason if cap else None) or f"Tool '{tool_name}' unavailable",
        )

    raw_text: str | None = None
    if eff_mode == "fixture":
        prof_dir = get_fixtures_root() / eff_profile
        raw_text, err_status, hint = _read_fixture_raw(spec, prof_dir)
        if err_status is not None or raw_text is None:
            return ToolExecutionResult(
                tool=tool_name,
                status=err_status or "unsupported",
                data=None,
                source=f"fixture:{eff_profile}:{spec.source_label}",
                took_ms=int((time.perf_counter() - t0) * 1000),
                hint=hint,
            )
    elif spec.command_type == "file":
        raw_text, err_status, hint = _read_live_file_source(spec)
        if err_status is not None or raw_text is None:
            return ToolExecutionResult(
                tool=tool_name,
                status=err_status or "unsupported",
                data=None,
                source=spec.source_label,
                took_ms=int((time.perf_counter() - t0) * 1000),
                hint=hint,
            )
    else:
        # Live subprocess execution (`shell=False`, fixed argv, timeout, 256 KB cap)
        if cap.resolved_binary is None:
            if spec.fallback_file_paths and Path(spec.fallback_file_paths[0]).exists():
                raw_text = _read_capped_file(Path(spec.fallback_file_paths[0]))
            else:
                return ToolExecutionResult(
                    tool=tool_name,
                    status="missing_binary",
                    data=None,
                    source=spec.source_label,
                    took_ms=int((time.perf_counter() - t0) * 1000),
                    hint=f"Binary '{spec.binary_name}' missing",
                )
        else:
            argv = [cap.resolved_binary, *spec.fixed_argv]
            geteuid = getattr(os, "geteuid", None)
            if spec.requires_root and (
                os.name != "posix" or geteuid is None or geteuid() != 0
            ):
                if not cfg.HW_SUDO_ENABLED:
                    return ToolExecutionResult(
                        tool=tool_name,
                        status="permission_denied",
                        data=None,
                        source=spec.source_label,
                        took_ms=int((time.perf_counter() - t0) * 1000),
                        hint=(
                            "Root privileges required for dmidecode. Run "
                            "scripts/install_sudoers.sh and set HW_SUDO_ENABLED=1."
                        ),
                    )
                sudo_bin = shutil.which("sudo", path="/usr/bin:/bin")
                if not sudo_bin:
                    return ToolExecutionResult(
                        tool=tool_name,
                        status="permission_denied",
                        data=None,
                        source=spec.source_label,
                        took_ms=int((time.perf_counter() - t0) * 1000),
                        hint="sudo binary not found for HW_SUDO_ENABLED=1",
                    )
                argv = [sudo_bin, "-n", "--", cap.resolved_binary, *spec.fixed_argv]

            try:
                proc = await asyncio.to_thread(
                    _run_subprocess_sync,
                    argv,
                    timeout_s=cfg.TOOL_TIMEOUT_S,
                    runner=subprocess_runner,
                )
            except subprocess.TimeoutExpired:
                return ToolExecutionResult(
                    tool=tool_name,
                    status="timeout",
                    data=None,
                    source=spec.source_label,
                    took_ms=int((time.perf_counter() - t0) * 1000),
                    hint=f"Tool exceeded {cfg.TOOL_TIMEOUT_S}s timeout",
                )
            except PermissionError as exc:
                return ToolExecutionResult(
                    tool=tool_name,
                    status="permission_denied",
                    data=None,
                    source=spec.source_label,
                    took_ms=int((time.perf_counter() - t0) * 1000),
                    hint=str(exc),
                )
            except OSError as exc:
                return ToolExecutionResult(
                    tool=tool_name,
                    status="unsupported",
                    data=None,
                    source=spec.source_label,
                    took_ms=int((time.perf_counter() - t0) * 1000),
                    hint=str(exc),
                )

            stdout_raw = (proc.stdout or b"")[:_MAX_OUTPUT_BYTES].decode("utf-8", errors="ignore")
            stderr_raw = (proc.stderr or b"")[:4096].decode("utf-8", errors="ignore")
            if proc.returncode != 0:
                err_lower = stderr_raw.lower()
                if any(
                    k in err_lower
                    for k in (
                        "permission denied",
                        "a password is required",
                        "sudo:",
                        "not permitted",
                    )
                ):
                    return ToolExecutionResult(
                        tool=tool_name,
                        status="permission_denied",
                        data=None,
                        source=spec.source_label,
                        took_ms=int((time.perf_counter() - t0) * 1000),
                        hint=stderr_raw.strip()[:220] or "Permission denied",
                    )
                return ToolExecutionResult(
                    tool=tool_name,
                    status="unsupported",
                    data=None,
                    source=spec.source_label,
                    took_ms=int((time.perf_counter() - t0) * 1000),
                    hint=stderr_raw.strip()[:220] or f"Exited with code {proc.returncode}",
                )

            if spec.name == "os_kernel":
                rel_p = Path("/etc/os-release")
                os_rel = _read_capped_file(rel_p) if rel_p.exists() else ""
                raw_text = f"{os_rel}\n{stdout_raw}"
            else:
                raw_text = stdout_raw

    assert raw_text is not None
    try:
        parsed_model = spec.parser(raw_text)
    except Exception as exc:
        return ToolExecutionResult(
            tool=tool_name,
            status="parse_error",
            data=None,
            source=(
                f"fixture:{eff_profile}:{spec.source_label}"
                if eff_mode == "fixture"
                else spec.source_label
            ),
            took_ms=int((time.perf_counter() - t0) * 1000),
            hint=f"Parser failed: {exc}",
        )

    return ToolExecutionResult(
        tool=tool_name,
        status="ok",
        data=parsed_model.model_dump(mode="json"),
        source=(
            f"fixture:{eff_profile}:{spec.source_label}"
            if eff_mode == "fixture"
            else spec.source_label
        ),
        took_ms=int((time.perf_counter() - t0) * 1000),
        hint=None,
    )
