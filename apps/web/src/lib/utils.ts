import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "—";
  const diffSec = Math.round((Date.now() - dt.getTime()) / 1000);
  if (Math.abs(diffSec) < 10) return "just now";
  if (diffSec < 60 && diffSec >= 0) return `${diffSec}s ago`;
  const diffMin = Math.round(diffSec / 60);
  if (diffMin < 60 && diffMin >= 0) return `${diffMin}m ago`;
  const diffHr = Math.round(diffMin / 60);
  if (diffHr < 24 && diffHr >= 0) return `${diffHr}h ago`;
  const diffDay = Math.round(diffHr / 24);
  if (diffDay < 30 && diffDay >= 0) return `${diffDay}d ago`;
  return dt.toLocaleDateString();
}

export function formatScore(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return val.toFixed(digits);
}

export function formatPercent(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return `${Math.round(val * 100)}%`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || Number.isNaN(bytes)) return "—";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value.toFixed(1)} ${units[idx]}`;
}

export function escapeCsvCell(value: unknown): string {
  const s = value === null || value === undefined ? "" : String(value);
  if (/[",\n\r]/.test(s)) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

const DROP_REASON_LABELS: Record<string, string> = {
  G1_status: "inactive",
  G2_author: "self",
  G3_blocked: "blocked competitor",
  blocked_author: "blocked competitor",
  G4_post_type: "type mismatch",
  G5_cap: "daily cap",
  G5_daily_cap: "daily cap",
  G6_industry: "excluded industry",
  G7_expired: "expired",
  G8_follow: "direct follow",
};

export function formatRoutingDrops(
  drops: Record<string, number> | null | undefined,
  technical = false,
): string {
  if (!drops || Object.keys(drops).length === 0) {
    return technical ? "Zero drops" : "All partners eligible";
  }
  const entries = Object.entries(drops).filter(([, count]) => Number(count) > 0);
  if (entries.length === 0) {
    return technical ? "Zero drops" : "All partners eligible";
  }
  if (technical) {
    return entries.map(([key, count]) => `${key} (${count})`).join(", ");
  }
  return entries
    .map(([key, count]) => `${count} ${DROP_REASON_LABELS[key] ?? key.replace(/^G\d+_/, "").replaceAll("_", " ")}`)
    .join(" · ");
}
