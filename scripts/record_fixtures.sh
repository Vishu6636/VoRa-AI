#!/usr/bin/env bash
# Record real read-only Linux hardware command outputs into fixtures/hw/<profile>/.
# Strips serial numbers, UUIDs, and hardware MAC addresses automatically.

set -euo pipefail

PROFILE="${1:-thinkpad-nvme}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
OUT_DIR="${REPO_ROOT}/fixtures/hw/${PROFILE}"

mkdir -p "${OUT_DIR}"
export LC_ALL=C

echo "Recording hardware fixtures for profile '${PROFILE}' into ${OUT_DIR}..."

if command -v lscpu >/dev/null 2>&1; then
  lscpu --json > "${OUT_DIR}/lscpu.json" 2>/dev/null || true
fi
cp /proc/cpuinfo "${OUT_DIR}/proc_cpuinfo.txt" 2>/dev/null || true
cp /proc/meminfo "${OUT_DIR}/proc_meminfo.txt" 2>/dev/null || true

if command -v dmidecode >/dev/null 2>&1; then
  if sudo -n dmidecode -t 16 -t 17 > "${OUT_DIR}/dmidecode.txt" 2>/dev/null; then
    sed -i -E 's/(Serial Number|Asset Tag|Part Number): .*/\1: [REDACTED]/g' "${OUT_DIR}/dmidecode.txt"
  else
    rm -f "${OUT_DIR}/dmidecode.txt"
    printf '__PERMISSION_DENIED__\ndmidecode requires elevated privileges.\n' > "${OUT_DIR}/dmidecode.denied"
  fi
fi

if command -v lsblk >/dev/null 2>&1; then
  lsblk --json --bytes -o NAME,TYPE,SIZE,ROTA,TRAN,MODEL,FSTYPE,MOUNTPOINTS > "${OUT_DIR}/lsblk.json" 2>/dev/null || true
fi
if command -v df >/dev/null 2>&1; then
  df -P -B1 > "${OUT_DIR}/df.txt" 2>/dev/null || true
fi
if command -v lspci >/dev/null 2>&1; then
  lspci -mm -nn > "${OUT_DIR}/lspci.txt" 2>/dev/null || true
fi
if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits > "${OUT_DIR}/nvidia_smi.txt" 2>/dev/null || true
fi
if command -v lsusb >/dev/null 2>&1; then
  lsusb > "${OUT_DIR}/lsusb.txt" 2>/dev/null || true
fi
if command -v ip >/dev/null 2>&1; then
  ip -j link show | sed -E 's/([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}/<redacted-mac>/g' > "${OUT_DIR}/ip_link.json" 2>/dev/null || true
fi

cp /etc/os-release "${OUT_DIR}/os_release.txt" 2>/dev/null || true
uname -srm > "${OUT_DIR}/uname.txt" 2>/dev/null || true

python3 - <<PY
import json, pathlib
out = pathlib.Path("${OUT_DIR}")

dmi_dir = pathlib.Path("/sys/class/dmi/id")
if dmi_dir.exists():
    fields = {}
    for k in ("sys_vendor", "product_name", "bios_version", "bios_date", "chassis_type"):
        p = dmi_dir / k
        if p.exists():
            fields[k] = p.read_text(errors="ignore").strip()
    if fields:
        (out / "dmi_id.json").write_text(json.dumps(fields, indent=2) + "\n")

bats = []
for b in sorted(pathlib.Path("/sys/class/power_supply").glob("BAT*")):
    def _rf(name):
        p = b / name
        return p.read_text(errors="ignore").strip() if p.exists() else None
    ef = _rf("energy_full")
    ed = _rf("energy_full_design")
    cap = _rf("capacity")
    cyc = _rf("cycle_count")
    bats.append({
        "name": b.name,
        "status": _rf("status") or "Unknown",
        "capacity_pct": int(cap) if cap and cap.isdigit() else None,
        "energy_full_wh": round(int(ef) / 1e6, 2) if ef and ef.isdigit() else None,
        "energy_full_design_wh": round(int(ed) / 1e6, 2) if ed and ed.isdigit() else None,
        "cycle_count": int(cyc) if cyc and cyc.isdigit() else None,
    })
if bats:
    (out / "battery.json").write_text(json.dumps(bats, indent=2) + "\n")

zones = []
for z in sorted(pathlib.Path("/sys/class/thermal").glob("thermal_zone*")):
    t_file, v_file = z / "type", z / "temp"
    if t_file.exists() and v_file.exists():
        raw_t = v_file.read_text(errors="ignore").strip()
        if raw_t.lstrip("-").isdigit():
            zones.append({"zone": z.name, "type": t_file.read_text(errors="ignore").strip(), "temp_millic": int(raw_t)})
(out / "thermal_zones.json").write_text(json.dumps(zones, indent=2) + "\n")
PY

echo "Done capturing sanitized fixtures to ${OUT_DIR}."
