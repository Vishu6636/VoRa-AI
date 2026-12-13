"""Security, registry audit, capability discovery, sudo -n, and safe executor tests."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from app.core.config import Settings
from app.hw.executor import execute_tool
from app.hw.redactor import redact_for_cloud
from app.hw.registry import (
    TOOL_REGISTRY,
    DiscoveredCapability,
    discover_capabilities,
    verify_registry_readonly,
)


def test_registry_has_at_least_10_tools_and_passes_readonly_audit() -> None:
    """AC-M4-01 / §11.9: Registry defines >= 10 read-only tools with zero forbidden flags/paths."""
    assert len(TOOL_REGISTRY) >= 10
    violations = verify_registry_readonly()
    assert violations == [], f"Read-only audit violations: {violations}"


def test_capability_discovery_per_fixture_profile() -> None:
    """AC-M4-03: Capabilities omit missing tools accurately per profile."""
    tp_caps = discover_capabilities(mode="fixture", profile="thinkpad-nvme")
    assert tp_caps["memory_slots"].available is True
    assert tp_caps["gpu_nvidia"].available is False

    gn_caps = discover_capabilities(mode="fixture", profile="gaming-nvidia")
    assert gn_caps["gpu_nvidia"].available is True

    vm_caps = discover_capabilities(mode="fixture", profile="minimal-vm")
    assert vm_caps["gpu_nvidia"].available is False
    assert vm_caps["battery_power"].available is False
    assert vm_caps["usb_devices"].available is False
    assert vm_caps["cpu_summary"].available is True


@pytest.mark.asyncio
async def test_executor_rejects_unknown_tools_and_hostile_args() -> None:
    """AC-M4-02 / AC-M4-05: Unknown tool names and hostile arguments are safely rejected."""
    unknown = await execute_tool("rm_rf_root", mode="fixture", profile="thinkpad-nvme")
    assert unknown.status == "unsupported"
    assert "Unknown" in (unknown.hint or "")

    hostile = await execute_tool(
        "cpu_summary",
        args={"cmd": "; cat /etc/shadow"},
        mode="fixture",
        profile="thinkpad-nvme",
    )
    assert hostile.status == "unsupported"
    assert "rejected" in (hostile.hint or "").lower()


@pytest.mark.asyncio
async def test_executor_live_enforces_shell_false_env_timeout_cap_and_sudo_n() -> None:
    """AC-M4-02 / AC-M4-04: Verify shell=False, minimal env, timeout, 256 KB cap, sudo -n."""
    captured_calls: list[dict[str, Any]] = []

    def _ok_runner(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        captured_calls.append({"argv": argv, "kwargs": kwargs})
        huge_comment = "A" * 300_000
        payload = (
            '{"lscpu": [{"field": "Architecture:", "data": "x86_64"}, '
            '{"field": "Model name:", "data": "Mock CPU"}, '
            '{"field": "CPU(s):", "data": "4"}, '
            f'{{"field": "Note:", "data": "{huge_comment}"}}]}}'
        ).encode()
        return subprocess.CompletedProcess(args=argv, returncode=0, stdout=payload, stderr=b"")

    caps = {
        "cpu_summary": DiscoveredCapability(
            spec=TOOL_REGISTRY["cpu_summary"],
            available=True,
            resolved_binary="/usr/bin/lscpu",
        ),
        "memory_slots": DiscoveredCapability(
            spec=TOOL_REGISTRY["memory_slots"],
            available=True,
            resolved_binary="/usr/sbin/dmidecode",
        ),
    }
    res = await execute_tool(
        "cpu_summary",
        capabilities=caps,
        mode="live",
        settings=Settings(ENV="test", HW_MODE="live", TOOL_TIMEOUT_S=5),
        subprocess_runner=_ok_runner,
    )
    assert len(captured_calls) == 1
    kw = captured_calls[0]["kwargs"]
    assert kw["shell"] is False
    assert kw["stdin"] == subprocess.DEVNULL
    assert kw["env"] == {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
    assert kw["timeout"] == 5
    # Output exceeded 256 KB cap so truncated JSON returns clean parse_error without crashing
    assert res.status == "parse_error"

    # Timeout handling -> status="timeout"
    def _timeout_runner(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(cmd=argv, timeout=5)

    t_res = await execute_tool(
        "cpu_summary",
        capabilities=caps,
        mode="live",
        settings=Settings(ENV="test", HW_MODE="live"),
        subprocess_runner=_timeout_runner,
    )
    assert t_res.status == "timeout"

    # Root-only tool returns permission_denied cleanly when HW_SUDO_ENABLED=0
    denied_res = await execute_tool(
        "memory_slots",
        capabilities=caps,
        mode="live",
        settings=Settings(ENV="test", HW_MODE="live", HW_SUDO_ENABLED=False),
    )
    assert denied_res.status == "permission_denied"

    # Fixture minimal-vm also returns permission_denied cleanly for memory_slots
    vm_denied = await execute_tool("memory_slots", mode="fixture", profile="minimal-vm")
    assert vm_denied.status == "permission_denied"


def test_cloud_redactor_strips_mac_uuid_ip_and_user_paths() -> None:
    """§13.7: Privacy redaction removes MACs, UUIDs, IPs, and usernames before Groq call."""
    raw = {
        "hostname": "vishu-thinkpad",
        "path": "/home/vishu/notes",
        "mac": "aa:bb:cc:dd:ee:ff",
        "ip": "192.168.1.42",
        "id": "123e4567-e89b-12d3-a456-426614174000",
        "cpu": "Ryzen 7",
    }
    clean = redact_for_cloud(raw)
    assert clean["hostname"] == "<redacted>"
    assert clean["path"] == "/home/<redacted-user>/notes"
    assert clean["mac"] == "<redacted>"
    assert clean["ip"] == "<redacted-ip>"
    assert clean["id"] == "<redacted-uuid>"
    assert clean["cpu"] == "Ryzen 7"
