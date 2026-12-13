"""Unit tests for all 13 Hardware Desk parsers (>=2 samples + malformed/empty per parser)."""

from __future__ import annotations

import pytest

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
from app.hw.registry import get_fixtures_root


def _fx(profile: str, filename: str) -> str:
    return (get_fixtures_root() / profile / filename).read_text(encoding="utf-8")


def test_parse_cpu_summary_lscpu_and_proc_cpuinfo_and_malformed() -> None:
    tp = parse_cpu_summary(_fx("thinkpad-nvme", "lscpu.json"))
    assert "Ryzen 7" in tp.model and tp.total_cores == 8 and tp.logical_cpus == 16

    gn = parse_cpu_summary(_fx("gaming-nvidia", "lscpu.json"))
    assert "i9-14900HX" in gn.model and gn.total_cores == 24 and gn.logical_cpus == 32

    vm = parse_cpu_summary(_fx("minimal-vm", "proc_cpuinfo.txt"))
    assert "QEMU" in vm.model and vm.logical_cpus == 2 and vm.source_kind == "/proc/cpuinfo"

    for bad in ("", "{}", "not valid cpu output"):
        with pytest.raises(ValueError):
            parse_cpu_summary(bad)


def test_parse_memory_usage_samples_and_malformed() -> None:
    tp = parse_memory_usage(_fx("thinkpad-nvme", "proc_meminfo.txt"))
    assert tp.total_human == "16 GB" and tp.total_bytes == 16777216 * 1024

    gn = parse_memory_usage(_fx("gaming-nvidia", "proc_meminfo.txt"))
    assert gn.total_human == "32 GB"

    for bad in ("", "MemFree: 1000 kB"):
        with pytest.raises(ValueError):
            parse_memory_usage(bad)


def test_parse_memory_slots_samples_and_malformed() -> None:
    tp = parse_memory_slots(_fx("thinkpad-nvme", "dmidecode.txt"))
    assert tp.total_slots == 2 and tp.used_slots == 1 and tp.free_slots == 1
    assert tp.installed_human == "16 GB" and tp.max_capacity_human == "64 GB"

    gn = parse_memory_slots(_fx("gaming-nvidia", "dmidecode.txt"))
    assert gn.total_slots == 2 and gn.used_slots == 2 and gn.free_slots == 0
    assert gn.installed_human == "32 GB"

    for bad in ("", "Handle 0x0001, DMI type 0\nBIOS Information\n\tVendor: Test"):
        with pytest.raises(ValueError):
            parse_memory_slots(bad)


def test_parse_storage_devices_nvme_rule_and_malformed() -> None:
    tp = parse_storage_devices(_fx("thinkpad-nvme", "lsblk.json"))
    assert len(tp.devices) == 1 and tp.devices[0].kind == "nvme"
    assert tp.devices[0].size_human == "512 GB"

    gn = parse_storage_devices(_fx("gaming-nvidia", "lsblk.json"))
    assert [d.kind for d in gn.devices] == ["nvme", "ssd"]

    vm = parse_storage_devices(_fx("minimal-vm", "lsblk.json"))
    assert vm.devices[0].kind == "virtual"

    # Name-based NVMe rule without TRAN populated + HDD + USB rule
    synthetic = (
        '{"blockdevices": ['
        '{"name": "nvme1n1", "type": "disk", "size": 1000000000000, "rota": false, "tran": null},'
        '{"name": "sdb", "type": "disk", "size": 2000000000000, "rota": true, "tran": "sata"},'
        '{"name": "sdc", "type": "disk", "size": 64000000000, "rota": false, "tran": "usb"}'
        "]}"
    )
    syn = parse_storage_devices(synthetic)
    assert [d.kind for d in syn.devices] == ["nvme", "hdd", "usb"]

    for bad in ("", '{"blockdevices": []}'):
        with pytest.raises(ValueError):
            parse_storage_devices(bad)


def test_parse_filesystem_usage_samples_and_malformed() -> None:
    tp = parse_filesystem_usage(_fx("thinkpad-nvme", "df.txt"))
    assert tp.filesystems[0].mount == "/" and tp.filesystems[0].size_human.endswith("GB")

    gn = parse_filesystem_usage(_fx("gaming-nvidia", "df.txt"))
    assert any(fs.mount == "/mnt/games" for fs in gn.filesystems)

    for bad in ("", "Filesystem 1B-blocks Used Available Capacity Mounted on\n"):
        with pytest.raises(ValueError):
            parse_filesystem_usage(bad)


def test_parse_gpu_devices_and_nvidia_samples_and_malformed() -> None:
    tp = parse_gpu_devices(_fx("thinkpad-nvme", "lspci.txt"))
    assert len(tp.gpus) == 1 and tp.gpus[0].is_discrete is False

    gn = parse_gpu_devices(_fx("gaming-nvidia", "lspci.txt"))
    assert len(gn.gpus) == 2 and any(g.is_discrete for g in gn.gpus)

    vm = parse_gpu_devices(_fx("minimal-vm", "lspci.txt"))
    assert vm.gpus == []

    with pytest.raises(ValueError):
        parse_gpu_devices("")

    nv1 = parse_gpu_nvidia(_fx("gaming-nvidia", "nvidia_smi.txt"))
    assert nv1.gpus[0].vram_mib == 8192 and nv1.gpus[0].vram_human == "8 GB"

    nv2 = parse_gpu_nvidia("NVIDIA RTX 4090, 24576, 560.35\n")
    assert nv2.gpus[0].vram_human == "24 GB"

    for bad in ("", "Bad, NotANumber, 1.0"):
        with pytest.raises(ValueError):
            parse_gpu_nvidia(bad)


def test_parse_system_identity_and_os_kernel_samples_and_malformed() -> None:
    tp_id = parse_system_identity(_fx("thinkpad-nvme", "dmi_id.json"))
    assert tp_id.sys_vendor == "LENOVO" and "ThinkPad T14" in tp_id.product_name

    gn_id = parse_system_identity(_fx("gaming-nvidia", "dmi_id.json"))
    assert "ROG Strix" in gn_id.product_name

    with pytest.raises(ValueError):
        parse_system_identity("{}")

    tp_os = parse_os_kernel(
        _fx("thinkpad-nvme", "os_release.txt") + "\n" + _fx("thinkpad-nvme", "uname.txt")
    )
    assert "Ubuntu 24.04" in tp_os.distro and tp_os.architecture == "x86_64"

    vm_os = parse_os_kernel(
        _fx("minimal-vm", "os_release.txt") + "\n" + _fx("minimal-vm", "uname.txt")
    )
    assert "Debian" in vm_os.distro

    with pytest.raises(ValueError):
        parse_os_kernel("")


def test_parse_battery_network_usb_and_thermal_samples_and_malformed() -> None:
    b1 = parse_battery_power(_fx("thinkpad-nvme", "battery.json"))
    assert b1.batteries[0].capacity_pct == 82 and b1.batteries[0].health_pct == 92.4
    b2 = parse_battery_power(_fx("gaming-nvidia", "battery.json"))
    assert b2.batteries[0].status == "Full"
    with pytest.raises(ValueError):
        parse_battery_power("[]")

    n1 = parse_network_adapters(_fx("thinkpad-nvme", "ip_link.json"))
    assert any(a.name == "wlp0s20f3" and a.mac_redacted for a in n1.adapters)
    n2 = parse_network_adapters(_fx("minimal-vm", "ip_link.json"))
    assert any(a.name == "eth0" for a in n2.adapters)
    with pytest.raises(ValueError):
        parse_network_adapters("[]")

    u1 = parse_usb_devices(_fx("thinkpad-nvme", "lsusb.txt"))
    assert len(u1.devices) == 4
    u2 = parse_usb_devices(_fx("gaming-nvidia", "lsusb.txt"))
    assert len(u2.devices) == 3
    for bad in ("", "not an lsusb line"):
        with pytest.raises(ValueError):
            parse_usb_devices(bad)

    t1 = parse_thermal_sensors(_fx("thinkpad-nvme", "thermal_zones.json"))
    assert t1.zones[0].temp_c == 45.0
    t2 = parse_thermal_sensors(_fx("gaming-nvidia", "thermal_zones.json"))
    assert t2.zones[0].temp_c == 57.0
    t3 = parse_thermal_sensors(_fx("minimal-vm", "thermal_zones.json"))
    assert t3.zones == []
    with pytest.raises(ValueError):
        parse_thermal_sensors("{}")
