"""Pure deterministic parsers for all 13 read-only Hardware Desk tools (§13.3)."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from app.hw.schemas import (
    BatteryItem,
    BatteryPowerData,
    CpuSummaryData,
    FilesystemItem,
    FilesystemUsageData,
    GpuDeviceItem,
    GpuDevicesData,
    GpuNvidiaData,
    GpuNvidiaItem,
    MemorySlotItem,
    MemorySlotsData,
    MemoryUsageData,
    NetworkAdapterItem,
    NetworkAdaptersData,
    OsKernelData,
    StorageDeviceItem,
    StorageDevicesData,
    SystemIdentityData,
    ThermalSensorsData,
    ThermalZoneItem,
    UsbDeviceItem,
    UsbDevicesData,
)

_NVME_NAME_RE = re.compile(r"^nvme\d+n\d+$")
_SIZE_UNIT_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(B|KB|KIB|MB|MIB|GB|GIB|TB|TIB)\s*$", re.I)
_LSUSB_RE = re.compile(
    r"^Bus\s+(\d+)\s+Device\s+(\d+):\s+ID\s+([0-9a-fA-F]{4}:[0-9a-fA-F]{4})\s*(.*)$"
)
_LSPCI_MM_RE = re.compile(r'^([0-9a-fA-F:.]+)\s+"([^"]+)"\s+"([^"]+)"\s+"([^"]+)"')
_PCI_ID_RE = re.compile(r"\[([0-9a-fA-F]{4})\]\s*$")


def format_bytes_human(num_bytes: int, *, binary_preferred: bool = False) -> str:
    """Format byte counts cleanly so grounding checks can match TB/GB/GiB/MB specs."""
    if num_bytes <= 0:
        return "0 B"
    if binary_preferred:
        gib = num_bytes / (1024**3)
        if gib >= 1024:
            tib = gib / 1024
            return f"{int(tib)} TiB" if tib.is_integer() else f"{tib:.1f} TiB"
        if gib >= 1:
            return f"{int(gib)} GB" if gib.is_integer() else f"{gib:.1f} GB"
        mib = num_bytes / (1024**2)
        return f"{int(mib)} MB" if mib.is_integer() else f"{mib:.1f} MB"

    # Storage / decimal GB or TB when cleanly divisible, otherwise 1 decimal
    for unit, div in (("TB", 1000**4), ("GB", 1000**3), ("MB", 1000**2)):
        if num_bytes >= div:
            val = num_bytes / div
            if abs(val - round(val)) < max(0.03, 0.002 * val):
                return f"{round(val)} {unit}"
            return f"{val:.1f} {unit}"
    return f"{num_bytes} B"


def _parse_size_to_bytes(raw: str) -> int | None:
    m = _SIZE_UNIT_RE.match(raw)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).upper()
    factors = {
        "B": 1,
        "KB": 1000,
        "KIB": 1024,
        "MB": 1024**2,
        "MIB": 1024**2,
        "GB": 1024**3,
        "GIB": 1024**3,
        "TB": 1024**4,
        "TIB": 1024**4,
    }
    return round(val * factors[unit])


def parse_cpu_summary(raw_text: str) -> CpuSummaryData:
    """Parse `lscpu --json` output OR fallback `/proc/cpuinfo` text."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Empty CPU output")

    if text.startswith("{"):
        obj = json.loads(text)
        rows = obj.get("lscpu")
        if not isinstance(rows, list) or not rows:
            raise ValueError("Missing lscpu entries")
        fields: dict[str, str] = {}
        for item in rows:
            if isinstance(item, dict) and "field" in item and "data" in item:
                fields[str(item["field"]).rstrip(":").strip().lower()] = str(item["data"]).strip()

        model = fields.get("model name")
        if not model:
            raise ValueError("Missing CPU model name")
        logical = int(float(fields.get("cpu(s)", "1")))
        threads = int(float(fields.get("thread(s) per core", "1")))
        cores_per_socket = int(
            float(fields.get("core(s) per socket", str(max(1, logical // max(1, threads)))))
        )
        sockets = int(float(fields.get("socket(s)", "1")))
        max_mhz_raw = fields.get("cpu max mhz")
        return CpuSummaryData(
            model=model,
            vendor=fields.get("vendor id", "Unknown"),
            architecture=fields.get("architecture", "unknown"),
            sockets=sockets,
            cores_per_socket=cores_per_socket,
            total_cores=sockets * cores_per_socket,
            threads_per_core=threads,
            logical_cpus=logical,
            max_mhz=round(float(max_mhz_raw), 1) if max_mhz_raw else None,
            virtualization=fields.get("virtualization"),
            source_kind="lscpu",
        )

    # /proc/cpuinfo fallback
    blocks = [b for b in text.split("\n\n") if "processor" in b]
    if not blocks:
        raise ValueError("Malformed /proc/cpuinfo")

    kv_list: list[dict[str, str]] = []
    for block in blocks:
        kv: dict[str, str] = {}
        for line in block.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                kv[k.strip().lower()] = v.strip()
        if kv:
            kv_list.append(kv)
    if not kv_list:
        raise ValueError("Empty /proc/cpuinfo blocks")

    first = kv_list[0]
    model = first.get("model name") or first.get("hardware")
    if not model:
        raise ValueError("Missing model name in /proc/cpuinfo")
    logical = len(kv_list)
    cores_raw = first.get("cpu cores")
    total_cores = int(cores_raw) if cores_raw and cores_raw.isdigit() else logical
    mhz_raw = first.get("cpu mhz")
    flags = first.get("flags", "")
    virt = (
        "vmx"
        if "vmx" in flags
        else ("svm" if "svm" in flags else ("hypervisor" if "hypervisor" in flags else None))
    )
    return CpuSummaryData(
        model=model,
        vendor=first.get("vendor_id", "Unknown"),
        architecture="x86_64" if "lm" in flags else "unknown",
        sockets=1,
        cores_per_socket=total_cores,
        total_cores=total_cores,
        threads_per_core=max(1, logical // max(1, total_cores)),
        logical_cpus=logical,
        max_mhz=round(float(mhz_raw), 1) if mhz_raw else None,
        virtualization=virt,
        source_kind="/proc/cpuinfo",
    )


def parse_memory_usage(raw_text: str) -> MemoryUsageData:
    """Parse `/proc/meminfo` text into normalized bytes + human strings."""
    if not raw_text.strip():
        raise ValueError("Empty /proc/meminfo")
    vals_kb: dict[str, int] = {}
    for line in raw_text.splitlines():
        if ":" not in line:
            continue
        k, rest = line.split(":", 1)
        parts = rest.strip().split()
        if parts and parts[0].isdigit():
            vals_kb[k.strip()] = int(parts[0])
    if "MemTotal" not in vals_kb:
        raise ValueError("MemTotal missing from /proc/meminfo")

    total_b = vals_kb["MemTotal"] * 1024
    free_b = vals_kb.get("MemFree", 0) * 1024
    avail_b = vals_kb.get("MemAvailable", free_b // 1024) * 1024
    swap_total_b = vals_kb.get("SwapTotal", 0) * 1024
    swap_free_b = vals_kb.get("SwapFree", 0) * 1024
    return MemoryUsageData(
        total_bytes=total_b,
        total_human=format_bytes_human(total_b, binary_preferred=True),
        available_bytes=avail_b,
        available_human=format_bytes_human(avail_b, binary_preferred=True),
        free_bytes=free_b,
        swap_total_bytes=swap_total_b,
        swap_total_human=format_bytes_human(swap_total_b, binary_preferred=True),
        swap_free_bytes=swap_free_b,
    )


def parse_memory_slots(raw_text: str) -> MemorySlotsData:
    """Parse `dmidecode -t 16 -t 17` into capacity, slot count, and per-DIMM entries."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Empty dmidecode output")

    sections = re.split(r"(?m)^Handle\s+0x[0-9a-fA-F]+.*$", text)
    max_cap_bytes: int | None = None
    max_cap_human: str | None = None
    declared_devices: int | None = None
    slots: list[MemorySlotItem] = []

    for sec in sections:
        lines = [line.strip() for line in sec.splitlines() if line.strip()]
        if not lines:
            continue
        header = lines[0]
        kv: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                kv[k.strip()] = v.strip()

        if header == "Physical Memory Array":
            if "Maximum Capacity" in kv:
                max_cap_bytes = _parse_size_to_bytes(kv["Maximum Capacity"])
                max_cap_human = kv["Maximum Capacity"]
            if "Number Of Devices" in kv and kv["Number Of Devices"].isdigit():
                declared_devices = int(kv["Number Of Devices"])
        elif header == "Memory Device":
            locator = kv.get("Locator", f"DIMM {len(slots)}")
            size_raw = kv.get("Size", "Unknown")
            size_b = _parse_size_to_bytes(size_raw)
            populated = size_b is not None and size_b > 0
            speed_mts: int | None = None
            speed_raw = kv.get("Speed", "")
            m_spd = re.search(r"(\d+)\s*(?:MT/s|MHz)", speed_raw)
            if m_spd:
                speed_mts = int(m_spd.group(1))
            mem_type = kv.get("Type")
            if mem_type and mem_type.lower() == "unknown":
                mem_type = None
            mfg = kv.get("Manufacturer")
            if mfg and mfg.lower() in ("not specified", "unknown"):
                mfg = None

            slots.append(
                MemorySlotItem(
                    locator=locator,
                    populated=populated,
                    size_bytes=size_b,
                    size_human=size_raw if populated else "Empty",
                    memory_type=mem_type,
                    speed_mts=speed_mts,
                    manufacturer=mfg,
                )
            )

    if not slots and max_cap_bytes is None:
        raise ValueError("No DMI Type 16/17 records found")

    total_slots = declared_devices if declared_devices is not None else len(slots)
    used_slots = sum(1 for s in slots if s.populated)
    free_slots = max(0, total_slots - used_slots)
    installed_b = sum(s.size_bytes or 0 for s in slots if s.populated)
    max_addable_b = max(0, max_cap_bytes - installed_b) if max_cap_bytes is not None else None

    return MemorySlotsData(
        max_capacity_bytes=max_cap_bytes,
        max_capacity_human=max_cap_human,
        total_slots=total_slots,
        used_slots=used_slots,
        free_slots=free_slots,
        installed_bytes=installed_b,
        installed_human=format_bytes_human(installed_b, binary_preferred=True),
        max_addable_bytes=max_addable_b,
        max_addable_human=(
            format_bytes_human(max_addable_b, binary_preferred=True)
            if max_addable_b is not None
            else None
        ),
        slots=slots,
    )


def _classify_disk_kind(
    name: str, tran: str | None, rota: bool, model: str | None
) -> Literal["nvme", "ssd", "hdd", "usb", "virtual"]:
    tran_l = (tran or "").strip().lower()
    if tran_l == "nvme" or _NVME_NAME_RE.match(name):
        return "nvme"
    if tran_l == "usb":
        return "usb"
    model_l = (model or "").lower()
    if name.startswith("vd") or "qemu" in model_l or "virtio" in model_l or "vmware" in model_l:
        return "virtual"
    if rota:
        return "hdd"
    return "ssd"


def _collect_mounts(node: dict[str, Any]) -> list[str]:
    mounts: list[str] = []
    for mp in node.get("mountpoints") or []:
        if isinstance(mp, str) and mp and mp not in mounts:
            mounts.append(mp)
    for child in node.get("children") or []:
        if isinstance(child, dict):
            for mp in _collect_mounts(child):
                if mp not in mounts:
                    mounts.append(mp)
    return mounts


def parse_storage_devices(raw_text: str) -> StorageDevicesData:
    """Parse `lsblk --json --bytes` into normalized disk kinds (NVMe rule enforced)."""
    if not raw_text.strip():
        raise ValueError("Empty lsblk output")
    obj = json.loads(raw_text)
    blockdevs = obj.get("blockdevices")
    if not isinstance(blockdevs, list):
        raise ValueError("Missing blockdevices array in lsblk")

    devices: list[StorageDeviceItem] = []
    for dev in blockdevs:
        if not isinstance(dev, dict):
            continue
        if dev.get("type") not in ("disk", None):
            continue
        name = str(dev.get("name") or "").strip()
        if not name:
            continue
        size_b = int(dev.get("size") or 0)
        rota = bool(dev.get("rota"))
        tran = str(dev["tran"]).strip() if dev.get("tran") else None
        model = str(dev["model"]).strip() if dev.get("model") else None
        kind = _classify_disk_kind(name, tran, rota, model)
        devices.append(
            StorageDeviceItem(
                name=name,
                kind=kind,
                size_bytes=size_b,
                size_human=format_bytes_human(size_b, binary_preferred=False),
                rotational=rota,
                transport=tran,
                model=model,
                mountpoints=_collect_mounts(dev),
            )
        )
    if not devices:
        raise ValueError("No physical/virtual disks found in lsblk")
    return StorageDevicesData(devices=devices)


def parse_filesystem_usage(raw_text: str) -> FilesystemUsageData:
    """Parse `df -P -B1` (and 1024-blocks POSIX df fallback)."""
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if len(lines) < 2:
        raise ValueError("Empty or incomplete df output")
    header = lines[0]
    mult = 1024 if ("1024-blocks" in header or "1K-blocks" in header) else 1

    items: list[FilesystemItem] = []
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 6:
            continue
        fs, total_s, used_s, avail_s, cap = parts[0], parts[1], parts[2], parts[3], parts[4]
        mount = " ".join(parts[5:])
        if not (total_s.isdigit() and used_s.isdigit() and avail_s.isdigit()):
            raise ValueError(f"Non-numeric df row: {line}")
        size_b = int(total_s) * mult
        used_b = int(used_s) * mult
        avail_b = int(avail_s) * mult
        items.append(
            FilesystemItem(
                filesystem=fs,
                mount=mount,
                size_bytes=size_b,
                size_human=format_bytes_human(size_b),
                used_bytes=used_b,
                used_human=format_bytes_human(used_b),
                avail_bytes=avail_b,
                avail_human=format_bytes_human(avail_b),
                use_pct=cap,
            )
        )
    if not items:
        raise ValueError("No filesystem rows parsed")
    return FilesystemUsageData(filesystems=items)


def parse_gpu_devices(raw_text: str) -> GpuDevicesData:
    """Parse `lspci -mm -nn` display controller classes (0300/0302/0380)."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Empty lspci output")

    gpus: list[GpuDeviceItem] = []
    for line in text.splitlines():
        m = _LSPCI_MM_RE.match(line.strip())
        if not m:
            continue
        slot, cls_raw, vendor_raw, model_raw = m.group(1), m.group(2), m.group(3), m.group(4)
        if not any(tag in cls_raw for tag in ("[0300]", "[0302]", "[0380]")):
            continue
        pci_id_parts: list[str] = []
        v_id = _PCI_ID_RE.search(vendor_raw)
        d_id = _PCI_ID_RE.search(model_raw)
        if v_id and d_id:
            pci_id_parts.append(f"{v_id.group(1).lower()}:{d_id.group(1).lower()}")
        vendor = _PCI_ID_RE.sub("", vendor_raw).strip()
        model = _PCI_ID_RE.sub("", model_raw).strip()
        is_discrete = (
            "nvidia" in vendor.lower()
            or "geforce" in model.lower()
            or "rtx" in model.lower()
        )
        gpus.append(
            GpuDeviceItem(
                slot=slot,
                device_class=cls_raw,
                vendor=vendor,
                model=model,
                pci_id=pci_id_parts[0] if pci_id_parts else None,
                is_discrete=is_discrete,
            )
        )
    return GpuDevicesData(gpus=gpus)


def parse_gpu_nvidia(raw_text: str) -> GpuNvidiaData:
    """Parse `nvidia-smi` CSV (`name,memory.total,driver_version`, noheader, nounits)."""
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("Empty nvidia-smi output")

    gpus: list[GpuNvidiaItem] = []
    for line in lines:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3 or not parts[1].isdigit():
            raise ValueError(f"Malformed nvidia-smi CSV row: {line}")
        vram_mib = int(parts[1])
        gpus.append(
            GpuNvidiaItem(
                name=parts[0],
                vram_mib=vram_mib,
                vram_human=format_bytes_human(vram_mib * 1024 * 1024, binary_preferred=True),
                driver_version=parts[2],
            )
        )
    return GpuNvidiaData(gpus=gpus)


def parse_system_identity(raw_text: str) -> SystemIdentityData:
    """Parse non-sensitive SMBIOS DMI JSON map (never serials or UUIDs)."""
    if not raw_text.strip():
        raise ValueError("Empty system_identity JSON")
    obj = json.loads(raw_text)
    if not isinstance(obj, dict) or not obj.get("product_name"):
        raise ValueError("Missing product_name in system_identity")
    return SystemIdentityData(
        sys_vendor=str(obj.get("sys_vendor", "Unknown")).strip(),
        product_name=str(obj["product_name"]).strip(),
        bios_version=str(obj.get("bios_version", "Unknown")).strip(),
        bios_date=str(obj["bios_date"]).strip() if obj.get("bios_date") else None,
        chassis_type=str(obj["chassis_type"]).strip() if obj.get("chassis_type") else None,
    )


def parse_os_kernel(raw_text: str) -> OsKernelData:
    """Parse combined `/etc/os-release` + `uname -srm` output."""
    if not raw_text.strip():
        raise ValueError("Empty OS/kernel output")
    os_fields: dict[str, str] = {}
    uname_line = ""
    for line in raw_text.splitlines():
        s = line.strip()
        if not s:
            continue
        if "=" in s and not s.startswith("Linux "):
            k, v = s.split("=", 1)
            os_fields[k.strip()] = v.strip().strip('"')
        elif s.startswith(("Linux ", "Darwin ")):
            uname_line = s
    if not os_fields and not uname_line:
        raise ValueError("Missing os-release and uname fields")

    u_parts = uname_line.split()
    kernel = u_parts[2] if len(u_parts) >= 3 else (uname_line or "unknown")
    arch = u_parts[3] if len(u_parts) >= 4 else "x86_64"
    return OsKernelData(
        distro=os_fields.get("PRETTY_NAME") or os_fields.get("NAME") or "Linux",
        version=os_fields.get("VERSION_ID", "unknown"),
        kernel=kernel,
        architecture=arch,
    )


def parse_battery_power(raw_text: str) -> BatteryPowerData:
    """Parse JSON list of `/sys/class/power_supply/BAT*` readings."""
    if not raw_text.strip():
        raise ValueError("Empty battery output")
    rows = json.loads(raw_text)
    if not isinstance(rows, list):
        raise ValueError("Battery JSON must be a list")
    items: list[BatteryItem] = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("name"):
            raise ValueError("Invalid battery entry")
        ef = row.get("energy_full_wh")
        ed = row.get("energy_full_design_wh")
        health = round((float(ef) / float(ed)) * 100.0, 1) if ef and ed and float(ed) > 0 else None
        items.append(
            BatteryItem(
                name=str(row["name"]),
                status=str(row.get("status", "Unknown")),
                capacity_pct=(
                    int(row["capacity_pct"]) if row.get("capacity_pct") is not None else None
                ),
                energy_full_wh=float(ef) if ef is not None else None,
                energy_full_design_wh=float(ed) if ed is not None else None,
                health_pct=health,
                cycle_count=int(row["cycle_count"]) if row.get("cycle_count") is not None else None,
            )
        )
    if not items:
        raise ValueError("No batteries present")
    return BatteryPowerData(batteries=items)


def parse_network_adapters(raw_text: str) -> NetworkAdaptersData:
    """Parse `ip -j link show` while discarding MAC addresses."""
    if not raw_text.strip():
        raise ValueError("Empty ip link output")
    rows = json.loads(raw_text)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Missing ip link adapter array")
    adapters: list[NetworkAdapterItem] = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("ifname"):
            raise ValueError("Malformed ip link item")
        adapters.append(
            NetworkAdapterItem(
                name=str(row["ifname"]),
                link_type=str(row.get("link_type", "unknown")),
                state=str(row.get("operstate", "UNKNOWN")),
                flags=[str(f) for f in (row.get("flags") or [])],
                mac_redacted=True,
            )
        )
    return NetworkAdaptersData(adapters=adapters)


def parse_usb_devices(raw_text: str) -> UsbDevicesData:
    """Parse `lsusb` output."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Empty lsusb output")
    devices: list[UsbDeviceItem] = []
    for line in text.splitlines():
        m = _LSUSB_RE.match(line.strip())
        if not m:
            raise ValueError(f"Malformed lsusb line: {line}")
        devices.append(
            UsbDeviceItem(
                bus=m.group(1),
                device=m.group(2),
                usb_id=m.group(3).lower(),
                description=m.group(4).strip() or "USB Device",
            )
        )
    return UsbDevicesData(devices=devices)


def parse_thermal_sensors(raw_text: str) -> ThermalSensorsData:
    """Parse thermal zone readings (JSON array of millidegrees C)."""
    if not raw_text.strip():
        raise ValueError("Empty thermal sensors output")
    rows = json.loads(raw_text)
    if not isinstance(rows, list):
        raise ValueError("Thermal sensors output must be a list")
    zones: list[ThermalZoneItem] = []
    for row in rows:
        if not isinstance(row, dict) or "zone" not in row or "temp_millic" not in row:
            raise ValueError("Malformed thermal zone entry")
        zones.append(
            ThermalZoneItem(
                zone=str(row["zone"]),
                sensor_type=str(row.get("type", "unknown")),
                temp_c=round(float(row["temp_millic"]) / 1000.0, 1),
            )
        )
    return ThermalSensorsData(zones=zones)
