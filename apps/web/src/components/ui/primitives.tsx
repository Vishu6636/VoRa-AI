"use client";

import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  Ban,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock,
  Copy,
  Filter,
  Inbox,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Terminal,
} from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { cn, formatScore } from "@/lib/utils";

export function ValmoraPanel({
  children,
  className,
  interactive = false,
}: {
  children: React.ReactNode;
  className?: string;
  interactive?: boolean;
}) {
  return (
    <div
      className={cn(
        "valmora-hairline rounded-2xl border border-border bg-surface/95 backdrop-blur-sm transition-all duration-150 ease-out",
        interactive && "hover:border-accent/45 hover:bg-surface",
        className,
      )}
    >
      {children}
    </div>
  );
}

export function ExpandableDrawer({
  summary,
  children,
  defaultOpen = false,
  badge,
  className,
  onToggle,
}: {
  summary: React.ReactNode;
  children: React.ReactNode;
  defaultOpen?: boolean;
  badge?: React.ReactNode;
  className?: string;
  onToggle?: (open: boolean) => void;
}) {
  const [open, setOpen] = useState(defaultOpen);

  return (
    <div
      className={cn(
        "valmora-hairline overflow-hidden rounded-xl border border-border bg-surface transition-colors duration-150",
        open && "border-accent/40",
        className,
      )}
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={() => {
          const next = !open;
          setOpen(next);
          onToggle?.(next);
        }}
        className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition-colors hover:bg-surface-2/60"
      >
        <div className="min-w-0 flex-1">{summary}</div>
        <div className="flex shrink-0 items-center gap-2">
          {badge}
          <ChevronDown
            className={cn(
              "h-4 w-4 text-text-muted transition-transform duration-150",
              open && "rotate-180 text-accent",
            )}
            aria-hidden="true"
          />
        </div>
      </button>

      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.18, ease: "easeOut" }}
            className="overflow-hidden border-t border-border bg-surface-2/40"
          >
            <div className="p-4">{children}</div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

export function OutcomeChip({
  outcome,
  label,
}: {
  outcome: string;
  label?: string;
}) {
  const norm = outcome.toLowerCase();
  if (norm === "notified" || norm === "followed" || norm === "delivered" || norm === "routed" || norm === "ok") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-ok/30 bg-ok/10 px-2.5 py-0.5 font-mono text-[11px] font-medium text-ok">
        <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
        {label || outcome}
      </span>
    );
  }
  if (norm === "blocked" || norm === "g3_blocked" || norm === "failed" || norm === "dead" || norm === "permission_denied") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-danger/30 bg-danger/10 px-2.5 py-0.5 font-mono text-[11px] font-medium text-danger">
        {norm.includes("blocked") ? (
          <ShieldAlert className="h-3 w-3" aria-hidden="true" />
        ) : (
          <Ban className="h-3 w-3" aria-hidden="true" />
        )}
        {label || outcome}
      </span>
    );
  }
  if (norm === "queued" || norm === "routing" || norm === "pending" || norm === "preview" || norm === "warn") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-warn/30 bg-warn/10 px-2.5 py-0.5 font-mono text-[11px] font-medium text-warn">
        <Clock className="h-3 w-3" aria-hidden="true" />
        {label || outcome}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-border bg-surface-2 px-2.5 py-0.5 font-mono text-[11px] font-medium text-text-muted">
      <Filter className="h-3 w-3" aria-hidden="true" />
      {label || outcome}
    </span>
  );
}

export function SimulatedBadge({ compact = false }: { compact?: boolean }) {
  return (
    <span
      title="Autonomous simulated B2B entity or recorded fixture hardware profile"
      className="inline-flex items-center gap-1 rounded-md border border-warn/30 bg-warn/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider text-warn"
    >
      <Sparkles className="h-2.5 w-2.5" aria-hidden="true" />
      {compact ? "SIM" : "SIMULATED"}
    </span>
  );
}

export function ScoreBar({
  label,
  value,
  tone = "accent",
}: {
  label: string;
  value: number | null | undefined;
  tone?: "accent" | "ok" | "warn" | "danger";
}) {
  const pct =
    value === null || value === undefined || Number.isNaN(value)
      ? 0
      : Math.max(0, Math.min(100, Math.round(value * 100)));
  const barColor =
    tone === "ok"
      ? "bg-ok"
      : tone === "warn"
        ? "bg-warn"
        : tone === "danger"
          ? "bg-danger"
          : "bg-accent";

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-[11px]">
        <span className="text-text-muted">{label}</span>
        <span className="font-mono font-medium text-text">{formatScore(value, 3)}</span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-2">
        <div
          className={cn("h-full rounded-full transition-all duration-300", barColor)}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

export function CopyButton({
  value,
  label = "Copy",
  className,
}: {
  value: string;
  label?: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);

  async function onCopy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      toast.success("Copied to clipboard");
      setTimeout(() => setCopied(false), 1800);
    } catch {
      toast.error("Clipboard copy unavailable");
    }
  }

  return (
    <button
      type="button"
      onClick={() => void onCopy()}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface-2 px-2.5 py-1 font-mono text-[11px] font-medium text-text transition hover:border-accent/60 hover:text-accent",
        className,
      )}
    >
      {copied ? (
        <Check className="h-3 w-3 text-ok" aria-hidden="true" />
      ) : (
        <Copy className="h-3 w-3" aria-hidden="true" />
      )}
      {copied ? "Copied" : label}
    </button>
  );
}

export function CurlSnippet({ title, command }: { title: string; command: string }) {
  return (
    <ExpandableDrawer
      summary={
        <div className="flex items-center gap-2 text-xs font-medium text-text">
          <Terminal className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          <span>{title}</span>
          <span className="font-mono text-[11px] text-text-muted">curl</span>
        </div>
      }
    >
      <div className="space-y-2">
        <div className="flex justify-end">
          <CopyButton value={command} label="Copy curl" />
        </div>
        <pre className="overflow-x-auto rounded-lg border border-border bg-bg p-3 font-mono text-[11px] leading-relaxed text-text">
          {command}
        </pre>
      </div>
    </ExpandableDrawer>
  );
}

export function SkeletonCard({ lines = 3 }: { lines?: number }) {
  return (
    <div className="valmora-hairline animate-pulse space-y-3 rounded-2xl border border-border bg-surface p-5">
      <div className="flex items-center justify-between gap-4">
        <div className="h-4 w-44 rounded bg-surface-2" />
        <div className="h-5 w-20 rounded-full bg-surface-2" />
      </div>
      {Array.from({ length: lines }).map((_, idx) => (
        <div
          key={idx}
          className={cn("h-3 rounded bg-surface-2", idx === lines - 1 ? "w-2/3" : "w-full")}
        />
      ))}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-border bg-surface/50 px-6 py-12 text-center">
      <div className="mb-3 rounded-xl border border-border bg-surface-2 p-3 text-text-muted">
        <Inbox className="h-6 w-6" aria-hidden="true" />
      </div>
      <h3 className="text-sm font-semibold text-text">{title}</h3>
      <p className="mt-1 max-w-md text-xs leading-relaxed text-text-muted">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorState({
  title = "Unable to load data",
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="flex flex-col items-start justify-between gap-4 rounded-2xl border border-danger/30 bg-danger/5 p-5 sm:flex-row sm:items-center"
    >
      <div className="flex items-start gap-3">
        <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-danger" aria-hidden="true" />
        <div>
          <h3 className="text-sm font-semibold text-text">{title}</h3>
          <p className="mt-1 font-mono text-xs text-text-muted">{message}</p>
        </div>
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-text transition hover:border-accent"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          Retry
        </button>
      )}
    </div>
  );
}
