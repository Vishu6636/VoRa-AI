"""Typed Pydantic schemas for Hardware Desk tools, API endpoints, and parsers (§13)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from app.schemas.common import StrictModel

ToolStatus = Literal[
    "ok",
    "missing_binary",
    "permission_denied",
    "timeout",
    "parse_error",
    "unsupported",
]

HwMode = Literal["live", "fixture", "helper"]


class EmptyToolArgs(StrictModel):
    """Strict zero-argument schema rejecting unexpected/hostile arguments."""


class CpuSummaryData(StrictModel):
    """Normalized output for cpu_summary."""

    model: str
    vendor: str
    architecture: str
    sockets: int
    cores_per_socket: int
    total_cores: int
    threads_per_core: int
    logical_cpus: int
    max_mhz: float | None = None
    virtualization: str | None = None
    source_kind: str = "lscpu"


class MemoryUsageData(StrictModel):
    """Normalized output for memory_usage (/proc/meminfo)."""

    total_bytes: int
    total_human: str
    available_bytes: int
    available_human: str
    free_bytes: int
    swap_total_bytes: int
    swap_total_human: str
    swap_free_bytes: int


class MemorySlotItem(StrictModel):
    """Individual DIMM slot entry from dmidecode."""

    locator: str
    populated: bool
    size_bytes: int | None = None
    size_human: str
    memory_type: str | None = None
    speed_mts: int | None = None
    manufacturer: str | None = None


class MemorySlotsData(StrictModel):
    """Normalized output for memory_slots (dmidecode -t 16 -t 17)."""

    max_capacity_bytes: int | None = None
    max_capacity_human: str | None = None
    total_slots: int
    used_slots: int
    free_slots: int
    installed_bytes: int
    installed_human: str
    max_addable_bytes: int | None = None
    max_addable_human: str | None = None
    slots: list[MemorySlotItem]


class StorageDeviceItem(StrictModel):
    """Physical block disk normalized output."""

    name: str
    kind: Literal["nvme", "ssd", "hdd", "usb", "virtual"]
    size_bytes: int
    size_human: str
    rotational: bool
    transport: str | None = None
    model: str | None = None
    mountpoints: list[str] = Field(default_factory=list)


class StorageDevicesData(StrictModel):
    """Normalized output for storage_devices."""

    devices: list[StorageDeviceItem]


class FilesystemItem(StrictModel):
    """Mounted filesystem capacity row."""

    filesystem: str
    mount: str
    size_bytes: int
    size_human: str
    used_bytes: int
    used_human: str
    avail_bytes: int
    avail_human: str
    use_pct: str


class FilesystemUsageData(StrictModel):
    """Normalized output for filesystem_usage."""

    filesystems: list[FilesystemItem]


class GpuDeviceItem(StrictModel):
    """PCI display adapter entry."""

    slot: str
    device_class: str
    vendor: str
    model: str
    pci_id: str | None = None
    is_discrete: bool


class GpuDevicesData(StrictModel):
    """Normalized output for gpu_devices (lspci)."""

    gpus: list[GpuDeviceItem]


class GpuNvidiaItem(StrictModel):
    """NVIDIA GPU details from nvidia-smi."""

    name: str
    vram_mib: int
    vram_human: str
    driver_version: str


class GpuNvidiaData(StrictModel):
    """Normalized output for gpu_nvidia."""

    gpus: list[GpuNvidiaItem]


class SystemIdentityData(StrictModel):
    """Normalized non-sensitive SMBIOS identity fields (serials/UUIDs omitted)."""

    sys_vendor: str
    product_name: str
    bios_version: str
    bios_date: str | None = None
    chassis_type: str | None = None


class OsKernelData(StrictModel):
    """Normalized OS distro and kernel details."""

    distro: str
    version: str
    kernel: str
    architecture: str


class BatteryItem(StrictModel):
    """Normalized battery health entry."""

    name: str
    status: str
    capacity_pct: int | None = None
    energy_full_wh: float | None = None
    energy_full_design_wh: float | None = None
    health_pct: float | None = None
    cycle_count: int | None = None


class BatteryPowerData(StrictModel):
    """Normalized output for battery_power."""

    batteries: list[BatteryItem]


class NetworkAdapterItem(StrictModel):
    """Normalized network interface with MAC redacted."""

    name: str
    link_type: str
    state: str
    flags: list[str] = Field(default_factory=list)
    mac_redacted: bool = True


class NetworkAdaptersData(StrictModel):
    """Normalized output for network_adapters."""

    adapters: list[NetworkAdapterItem]


class UsbDeviceItem(StrictModel):
    """Normalized USB device line."""

    bus: str
    device: str
    usb_id: str
    description: str


class UsbDevicesData(StrictModel):
    """Normalized output for usb_devices."""

    devices: list[UsbDeviceItem]


class ThermalZoneItem(StrictModel):
    """Normalized thermal sensor zone."""

    zone: str
    sensor_type: str
    temp_c: float


class ThermalSensorsData(StrictModel):
    """Normalized output for thermal_sensors."""

    zones: list[ThermalZoneItem]


class ToolExecutionResult(StrictModel):
    """Normalized result envelope returned by the hardware executor."""

    tool: str
    status: ToolStatus
    data: dict[str, Any] | None = None
    source: str
    took_ms: int
    hint: str | None = None


class HwToolTraceEntry(StrictModel):
    """Client-visible tool trace entry returned alongside chat answers."""

    tool: str
    status: ToolStatus
    source: str
    took_ms: int
    cached: bool = False
    data: dict[str, Any] | None = None
    hint: str | None = None


class HwCapabilitiesResponse(StrictModel):
    """Response for GET /api/v1/hardware/capabilities."""

    mode: HwMode
    profile: str
    simulated: bool
    provider: Literal["groq", "ollama", "fake"]
    tools_available: list[str]
    tools_missing: dict[str, str]
    sudo_enabled: bool
    available_profiles: list[str]


class HwToolCatalogItem(StrictModel):
    """Metadata row for GET /api/v1/hardware/tools."""

    name: str
    description: str
    source: str
    requires_root: bool
    available: bool
    unavailable_reason: str | None = None


class HwSessionCreateRequest(StrictModel):
    """Payload for POST /api/v1/hardware/sessions."""

    mode: Literal["live", "fixture"] | None = None
    profile: str | None = Field(default=None, min_length=2, max_length=40)


class HwMessageView(StrictModel):
    """Stored Hardware Desk message entry."""

    id: int
    role: Literal["user", "assistant"]
    content: str
    tool_trace: list[HwToolTraceEntry] | None = None
    grounded: bool | None = None
    created_at: datetime


class HwSessionView(StrictModel):
    """Hardware Desk session metadata and optional transcript."""

    id: uuid.UUID
    profile: str
    mode: HwMode
    simulated: bool
    provider: Literal["groq", "ollama", "fake"]
    created_at: datetime
    last_active_at: datetime
    messages: list[HwMessageView] = Field(default_factory=list)


class HwMessageCreateRequest(StrictModel):
    """Payload for POST /api/v1/hardware/sessions/{id}/messages."""

    message: str = Field(min_length=2, max_length=600)


class HwChatResponse(StrictModel):
    """Response for POST /api/v1/hardware/sessions/{id}/messages."""

    session_id: uuid.UUID
    answer: str
    grounded: bool
    ungrounded_claims: list[str] = Field(default_factory=list)
    tool_trace: list[HwToolTraceEntry] = Field(default_factory=list)
    mode: HwMode
    profile: str
    simulated: bool
    provider: Literal["groq", "ollama", "fake"]
