"""Strictly allow-listed read-only tool registry and startup capability discovery (§13.1)."""

from __future__ import annotations

import os
import re
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.hw.parsers import (
    parse_battery_power,
    parse_cpu_summary,
    parse_filesystem_usage,
    parse_gpu_devices,
    parse_gpu_nvidia,
    parse_memory_slots,
    parse_memory_usage,
    parse_network_adapters,
    parse_os_kernel,
    parse_storage_devices,
    parse_system_identity,
    parse_thermal_sensors,
    parse_usb_devices,
)
from app.hw.schemas import EmptyToolArgs, HwMode

_SHELL_META_RE = re.compile(r"[;&|`$><\\]")
_FORBIDDEN_FLAGS = frozenset(
    {"-w", "--write", "rm", "dd", "mkfs", "chmod", "chown", "shutdown", "reboot", "tee", "kill"}
)
_ALLOWED_FILE_PREFIXES = ("/proc/", "/sys/", "/etc/os-release")


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """Immutable definition of one read-only hardware inspection tool."""

    name: str
    description: str
    command_type: str  # "exec" | "file"
    binary_name: str | None
    fixed_argv: tuple[str, ...]
    requires_root: bool
    file_paths: tuple[str, ...]
    fixture_files: tuple[str, ...]
    parser: Callable[[str], BaseModel]
    source_label: str
    fallback_file_paths: tuple[str, ...] = ()
    fallback_fixture_files: tuple[str, ...] = ()
    args_schema: type[BaseModel] = EmptyToolArgs


TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="cpu_summary",
        description=(
            "Get CPU model, vendor, architecture, sockets, cores, "
            "threads, max MHz, and virtualization support."
        ),
        command_type="exec",
        binary_name="lscpu",
        fixed_argv=("--json",),
        requires_root=False,
        file_paths=(),
        fallback_file_paths=("/proc/cpuinfo",),
        fixture_files=("lscpu.json",),
        fallback_fixture_files=("proc_cpuinfo.txt",),
        parser=parse_cpu_summary,
        source_label="lscpu --json (/proc/cpuinfo fallback)",
    ),
    ToolSpec(
        name="memory_usage",
        description="Get total, available, free RAM and swap capacity from /proc/meminfo.",
        command_type="file",
        binary_name=None,
        fixed_argv=(),
        requires_root=False,
        file_paths=("/proc/meminfo",),
        fixture_files=("proc_meminfo.txt",),
        parser=parse_memory_usage,
        source_label="/proc/meminfo",
    ),
    ToolSpec(
        name="memory_slots",
        description=(
            "Inspect physical RAM DIMM slots, populated vs empty slots, "
            "speed, type, and motherboard maximum RAM capacity (requires root/sudo)."
        ),
        command_type="exec",
        binary_name="dmidecode",
        fixed_argv=("-t", "16", "-t", "17"),
        requires_root=True,
        file_paths=(),
        fixture_files=("dmidecode.txt", "dmidecode.denied"),
        parser=parse_memory_slots,
        source_label="dmidecode -t 16 -t 17",
    ),
    ToolSpec(
        name="storage_devices",
        description=(
            "List physical disks with size, type (NVMe/SSD/HDD/USB/virtual), "
            "model, transport, and mountpoints."
        ),
        command_type="exec",
        binary_name="lsblk",
        fixed_argv=(
            "--json",
            "--bytes",
            "-o",
            "NAME,TYPE,SIZE,ROTA,TRAN,MODEL,FSTYPE,MOUNTPOINTS",
        ),
        requires_root=False,
        file_paths=(),
        fixture_files=("lsblk.json",),
        parser=parse_storage_devices,
        source_label="lsblk --json --bytes",
    ),
    ToolSpec(
        name="filesystem_usage",
        description="Get mounted filesystem sizes, used bytes, and free space.",
        command_type="exec",
        binary_name="df",
        fixed_argv=("-P", "-B1"),
        requires_root=False,
        file_paths=(),
        fixture_files=("df.txt",),
        parser=parse_filesystem_usage,
        source_label="df -P -B1",
    ),
    ToolSpec(
        name="gpu_devices",
        description="List integrated and discrete GPUs discovered via PCI bus (lspci).",
        command_type="exec",
        binary_name="lspci",
        fixed_argv=("-mm", "-nn"),
        requires_root=False,
        file_paths=(),
        fixture_files=("lspci.txt",),
        parser=parse_gpu_devices,
        source_label="lspci -mm -nn",
    ),
    ToolSpec(
        name="gpu_nvidia",
        description=(
            "Query NVIDIA GPU name, VRAM capacity, and driver version "
            "via nvidia-smi (only available when an NVIDIA GPU is present)."
        ),
        command_type="exec",
        binary_name="nvidia-smi",
        fixed_argv=(
            "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader,nounits",
        ),
        requires_root=False,
        file_paths=(),
        fixture_files=("nvidia_smi.txt",),
        parser=parse_gpu_nvidia,
        source_label="nvidia-smi",
    ),
    ToolSpec(
        name="system_identity",
        description=(
            "Read vendor, product name, BIOS version/date, and chassis type "
            "from sysfs DMI (never serials or UUIDs)."
        ),
        command_type="file",
        binary_name=None,
        fixed_argv=(),
        requires_root=False,
        file_paths=(
            "/sys/class/dmi/id/sys_vendor",
            "/sys/class/dmi/id/product_name",
            "/sys/class/dmi/id/bios_version",
            "/sys/class/dmi/id/bios_date",
            "/sys/class/dmi/id/chassis_type",
        ),
        fixture_files=("dmi_id.json",),
        parser=parse_system_identity,
        source_label="/sys/class/dmi/id/*",
    ),
    ToolSpec(
        name="os_kernel",
        description="Get Linux OS distribution, version, kernel release, and architecture.",
        command_type="exec",
        binary_name="uname",
        fixed_argv=("-srm",),
        requires_root=False,
        file_paths=("/etc/os-release",),
        fixture_files=("os_release.txt", "uname.txt"),
        parser=parse_os_kernel,
        source_label="/etc/os-release + uname -srm",
    ),
    ToolSpec(
        name="battery_power",
        description=(
            "Read laptop battery charge percentage, status, "
            "design vs full energy capacity, and cycle count."
        ),
        command_type="file",
        binary_name=None,
        fixed_argv=(),
        requires_root=False,
        file_paths=("/sys/class/power_supply",),
        fixture_files=("battery.json",),
        parser=parse_battery_power,
        source_label="/sys/class/power_supply/BAT*",
    ),
    ToolSpec(
        name="network_adapters",
        description="List network interfaces and link state with MAC addresses redacted.",
        command_type="exec",
        binary_name="ip",
        fixed_argv=("-j", "link", "show"),
        requires_root=False,
        file_paths=(),
        fixture_files=("ip_link.json",),
        parser=parse_network_adapters,
        source_label="ip -j link show",
    ),
    ToolSpec(
        name="usb_devices",
        description="List connected USB buses, vendor:product IDs, and device descriptions.",
        command_type="exec",
        binary_name="lsusb",
        fixed_argv=(),
        requires_root=False,
        file_paths=(),
        fixture_files=("lsusb.txt",),
        parser=parse_usb_devices,
        source_label="lsusb",
    ),
    ToolSpec(
        name="thermal_sensors",
        description="Read hardware thermal zone temperatures in Celsius from sysfs.",
        command_type="file",
        binary_name=None,
        fixed_argv=(),
        requires_root=False,
        file_paths=("/sys/class/thermal",),
        fixture_files=("thermal_zones.json",),
        parser=parse_thermal_sensors,
        source_label="/sys/class/thermal/thermal_zone*",
    ),
)

TOOL_REGISTRY: dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_SPECS}


def get_fixtures_root() -> Path:
    """Resolve fixtures/hw across repo root, API dir fallback, or HW_FIXTURES_DIR override."""
    env_override = os.environ.get("HW_FIXTURES_DIR", "").strip()
    if env_override:
        return Path(env_override)
    here = Path(__file__).resolve()
    candidates = [
        here.parents[4] / "fixtures" / "hw",
        here.parents[2] / "fixtures" / "hw",
        Path.cwd() / "fixtures" / "hw",
    ]
    for cand in candidates:
        if cand.exists():
            return cand
    return candidates[0]


def list_fixture_profiles() -> list[str]:
    """Return sorted profile names containing valid hardware fixture directories."""
    root = get_fixtures_root()
    if not root.exists():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir())


def verify_registry_readonly() -> list[str]:
    """Static safety audit proving every registered tool is strictly read-only (§11.9)."""
    violations: list[str] = []
    for spec in TOOL_SPECS:
        if spec.command_type not in ("exec", "file"):
            violations.append(f"{spec.name}: invalid command_type {spec.command_type}")
        if spec.binary_name and _SHELL_META_RE.search(spec.binary_name):
            violations.append(f"{spec.name}: shell char in binary {spec.binary_name}")
        for arg in spec.fixed_argv:
            if _SHELL_META_RE.search(arg):
                violations.append(f"{spec.name}: shell char in arg {arg}")
            if arg.lower() in _FORBIDDEN_FLAGS:
                violations.append(f"{spec.name}: forbidden flag {arg}")
        for path_str in (*spec.file_paths, *spec.fallback_file_paths):
            if not path_str.startswith(_ALLOWED_FILE_PREFIXES):
                violations.append(f"{spec.name}: disallowed file path {path_str}")
            if "serial" in path_str.lower() or "uuid" in path_str.lower():
                violations.append(f"{spec.name}: forbidden serial/uuid path {path_str}")
    return violations


def _is_safe_executable(resolved_path: str) -> tuple[bool, str | None]:
    p = Path(resolved_path)
    if not p.is_absolute() or not p.exists():
        return False, "binary path is not absolute or missing"
    if os.name == "posix":
        try:
            st = p.stat()
        except OSError as exc:
            return False, f"stat failed: {exc}"
        if st.st_uid != 0:
            return False, "binary is not root-owned"
        if bool(st.st_mode & stat.S_IWOTH):
            return False, "binary is world-writable"
    return True, None


@dataclass(frozen=True, slots=True)
class DiscoveredCapability:
    """Resolved runtime availability of one tool."""

    spec: ToolSpec
    available: bool
    resolved_binary: str | None = None
    reason: str | None = None


def discover_capabilities(
    *,
    mode: HwMode | None = None,
    profile: str | None = None,
    settings: Settings | None = None,
) -> dict[str, DiscoveredCapability]:
    """Discover which tools exist and are safe to expose for the active mode/profile."""
    cfg = settings or get_settings()
    eff_mode: HwMode = mode or cfg.HW_MODE
    eff_profile = profile or cfg.HW_FIXTURE_PROFILE_DEFAULT
    out: dict[str, DiscoveredCapability] = {}

    if eff_mode == "fixture":
        prof_dir = get_fixtures_root() / eff_profile
        for spec in TOOL_SPECS:
            if not prof_dir.exists():
                out[spec.name] = DiscoveredCapability(
                    spec=spec, available=False, reason=f"Profile '{eff_profile}' not found"
                )
                continue
            has_primary = any((prof_dir / fname).exists() for fname in spec.fixture_files)
            has_fallback = any((prof_dir / fname).exists() for fname in spec.fallback_fixture_files)
            if has_primary or has_fallback:
                out[spec.name] = DiscoveredCapability(spec=spec, available=True)
            else:
                out[spec.name] = DiscoveredCapability(
                    spec=spec,
                    available=False,
                    reason=f"Not present in profile '{eff_profile}'",
                )
        return out

    # live or helper local discovery via shutil.which + safety ownership check
    for spec in TOOL_SPECS:
        if spec.command_type == "file":
            if spec.name == "battery_power":
                ps = Path("/sys/class/power_supply")
                ok = ps.exists() and any(ps.glob("BAT*"))
                reason = None if ok else "No /sys/class/power_supply/BAT* battery found"
                out[spec.name] = DiscoveredCapability(spec=spec, available=ok, reason=reason)
            elif spec.name == "thermal_sensors":
                th = Path("/sys/class/thermal")
                ok = th.exists() and any(th.glob("thermal_zone*"))
                reason = None if ok else "No /sys/class/thermal/thermal_zone* found"
                out[spec.name] = DiscoveredCapability(spec=spec, available=ok, reason=reason)
            else:
                ok = any(Path(fp).exists() for fp in spec.file_paths)
                reason = None if ok else "Required kernel sysfs/proc file not present"
                out[spec.name] = DiscoveredCapability(spec=spec, available=ok, reason=reason)
            continue

        assert spec.binary_name is not None
        found = shutil.which(spec.binary_name, path="/usr/sbin:/usr/bin:/sbin:/bin")
        if found:
            safe, safe_err = _is_safe_executable(found)
            if safe:
                out[spec.name] = DiscoveredCapability(
                    spec=spec, available=True, resolved_binary=found
                )
            else:
                out[spec.name] = DiscoveredCapability(spec=spec, available=False, reason=safe_err)
        elif spec.fallback_file_paths and any(Path(p).exists() for p in spec.fallback_file_paths):
            out[spec.name] = DiscoveredCapability(spec=spec, available=True)
        else:
            out[spec.name] = DiscoveredCapability(
                spec=spec,
                available=False,
                reason=f"Binary '{spec.binary_name}' missing on PATH",
            )

    return out


def build_openai_tool_schemas(
    capabilities: dict[str, DiscoveredCapability],
) -> list[dict[str, Any]]:
    """Build Groq / Ollama tool schemas strictly for discovered available tools."""
    schemas: list[dict[str, Any]] = []
    for name, cap in capabilities.items():
        if not cap.available:
            continue
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": cap.spec.description,
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                },
            }
        )
    return schemas
