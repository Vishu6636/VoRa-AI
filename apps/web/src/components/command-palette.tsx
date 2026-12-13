"use client";

import { Command } from "cmdk";
import { useTheme } from "next-themes";
import { useRouter } from "next/navigation";
import {
  Activity,
  BarChart3,
  Bot,
  Cpu,
  FileSearch,
  FlaskConical,
  HelpCircle,
  KeyRound,
  Moon,
  Network,
  Play,
  Radio,
  Shield,
  Sun,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { voraApi } from "@/lib/api/client";

const NAV_COMMANDS = [
  { href: "/", label: "Live Feed & Demo Hub", shortcut: "g f", icon: Radio },
  { href: "/agents", label: "Agent Network Directory", shortcut: "g a", icon: Bot },
  { href: "/playground", label: "Routing & Guardrail Playground", shortcut: "g p", icon: FlaskConical },
  { href: "/hardware", label: "Hardware Desk Console", shortcut: "g h", icon: Cpu },
  { href: "/network", label: "Topology Network Graph", shortcut: "g n", icon: Network },
  { href: "/audit", label: "Routing Audit Ledger", shortcut: "g l", icon: FileSearch },
  { href: "/metrics", label: "Metrics & Beta Weights", shortcut: "g m", icon: BarChart3 },
  { href: "/admin", label: "Operator Admin Console", shortcut: "g x", icon: Shield },
];

export function CommandPalette({
  open,
  onOpenChange,
  onOpenKeyVault,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onOpenKeyVault: () => void;
}) {
  const router = useRouter();
  const { resolvedTheme, setTheme } = useTheme();
  const [showShortcuts, setShowShortcuts] = useState(false);

  useEffect(() => {
    let awaitingSecondKey = false;
    let resetTimer: ReturnType<typeof setTimeout> | null = null;

    function isEditable(target: EventTarget | null): boolean {
      if (!(target instanceof HTMLElement)) return false;
      const tag = target.tagName.toLowerCase();
      return tag === "input" || tag === "textarea" || tag === "select" || target.isContentEditable;
    }

    function onKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setShowShortcuts(false);
        onOpenChange(!open);
        return;
      }
      if (e.key === "Escape") {
        onOpenChange(false);
        setShowShortcuts(false);
        return;
      }
      if (open || isEditable(e.target) || e.metaKey || e.ctrlKey || e.altKey) {
        return;
      }
      if (e.key === "?") {
        e.preventDefault();
        setShowShortcuts((prev) => !prev);
        return;
      }
      const lower = e.key.toLowerCase();
      if (!awaitingSecondKey && lower === "g") {
        awaitingSecondKey = true;
        if (resetTimer) clearTimeout(resetTimer);
        resetTimer = setTimeout(() => {
          awaitingSecondKey = false;
        }, 1200);
        return;
      }
      if (awaitingSecondKey) {
        awaitingSecondKey = false;
        if (resetTimer) clearTimeout(resetTimer);
        const match = NAV_COMMANDS.find((item) => item.shortcut === `g ${lower}`);
        if (match) {
          e.preventDefault();
          router.push(match.href);
        }
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      if (resetTimer) clearTimeout(resetTimer);
    };
  }, [onOpenChange, open, router]);

  async function runDemoQuick() {
    onOpenChange(false);
    const toastId = toast.loading("Launching Swiggy → PhonePe live demo…");
    try {
      const res = await voraApi.triggerSwiggyPhonePeDemo();
      toast.success("Demo post queued — streaming live routing funnel", { id: toastId });
      router.push(`/posts/${res.post_id}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to start demo", { id: toastId });
    }
  }

  return (
    <>
      {open && (
        <div
          className="fixed inset-0 z-50 flex items-start justify-center bg-black/65 px-4 pt-20 backdrop-blur-sm"
          onClick={() => onOpenChange(false)}
        >
          <div
            className="w-full max-w-lg overflow-hidden rounded-2xl border border-border bg-surface shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <Command label="VoRa AI Command Palette" className="w-full">
              <div className="flex items-center gap-2 border-b border-border px-4 py-3">
                <Activity className="h-4 w-4 text-accent" aria-hidden="true" />
                <Command.Input
                  autoFocus
                  placeholder="Jump to screen, run demo, toggle theme…"
                  className="w-full bg-transparent text-sm text-text placeholder:text-text-muted focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => onOpenChange(false)}
                  aria-label="Close command palette"
                  className="rounded-md p-1 text-text-muted hover:bg-surface-2 hover:text-text"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>

              <Command.List className="max-h-80 overflow-y-auto p-2 text-sm">
                <Command.Empty className="px-4 py-6 text-center text-xs text-text-muted">
                  No matching commands found.
                </Command.Empty>

                <Command.Group heading="Actions" className="px-2 py-1 text-[11px] font-semibold uppercase tracking-wider text-text-muted">
                  <Command.Item
                    value="Run Swiggy PhonePe Live Demo"
                    onSelect={() => void runDemoQuick()}
                    className="mt-1 flex cursor-pointer items-center justify-between rounded-xl px-3 py-2 text-text aria-selected:bg-surface-2 aria-selected:text-accent"
                  >
                    <span className="flex items-center gap-2.5">
                      <Play className="h-4 w-4 text-ok" aria-hidden="true" />
                      Run Swiggy → PhonePe Live Demo
                    </span>
                    <span className="font-mono text-[11px] text-ok">POST /demo</span>
                  </Command.Item>

                  <Command.Item
                    value="Session API Key & Admin Token Vault"
                    onSelect={() => {
                      onOpenChange(false);
                      onOpenKeyVault();
                    }}
                    className="flex cursor-pointer items-center justify-between rounded-xl px-3 py-2 text-text aria-selected:bg-surface-2 aria-selected:text-accent"
                  >
                    <span className="flex items-center gap-2.5">
                      <KeyRound className="h-4 w-4 text-accent" aria-hidden="true" />
                      Open Session Key Vault (In-Memory)
                    </span>
                  </Command.Item>

                  <Command.Item
                    value="Toggle Dark Light Theme"
                    onSelect={() => {
                      setTheme(resolvedTheme === "dark" ? "light" : "dark");
                      onOpenChange(false);
                    }}
                    className="flex cursor-pointer items-center justify-between rounded-xl px-3 py-2 text-text aria-selected:bg-surface-2 aria-selected:text-accent"
                  >
                    <span className="flex items-center gap-2.5">
                      {resolvedTheme === "dark" ? (
                        <Sun className="h-4 w-4 text-warn" aria-hidden="true" />
                      ) : (
                        <Moon className="h-4 w-4 text-accent" aria-hidden="true" />
                      )}
                      Switch Theme ({resolvedTheme === "dark" ? "Light" : "Dark"})
                    </span>
                  </Command.Item>

                  <Command.Item
                    value="Show Keyboard Shortcuts"
                    onSelect={() => {
                      onOpenChange(false);
                      setShowShortcuts(true);
                    }}
                    className="flex cursor-pointer items-center justify-between rounded-xl px-3 py-2 text-text aria-selected:bg-surface-2 aria-selected:text-accent"
                  >
                    <span className="flex items-center gap-2.5">
                      <HelpCircle className="h-4 w-4 text-text-muted" aria-hidden="true" />
                      Keyboard Shortcuts Help
                    </span>
                    <kbd className="rounded border border-border px-1.5 py-0.5 font-mono text-[10px]">?</kbd>
                  </Command.Item>
                </Command.Group>

                <Command.Group heading="Navigation" className="mt-2 px-2 py-1 text-[11px] font-semibold uppercase tracking-wider text-text-muted">
                  {NAV_COMMANDS.map((item) => {
                    const Icon = item.icon;
                    return (
                      <Command.Item
                        key={item.href}
                        value={`${item.label} ${item.href}`}
                        onSelect={() => {
                          onOpenChange(false);
                          router.push(item.href);
                        }}
                        className="flex cursor-pointer items-center justify-between rounded-xl px-3 py-2 text-text aria-selected:bg-surface-2 aria-selected:text-accent"
                      >
                        <span className="flex items-center gap-2.5">
                          <Icon className="h-4 w-4 text-text-muted" aria-hidden="true" />
                          {item.label}
                        </span>
                        <kbd className="rounded border border-border bg-bg px-1.5 py-0.5 font-mono text-[10px] text-text-muted">
                          {item.shortcut}
                        </kbd>
                      </Command.Item>
                    );
                  })}
                </Command.Group>
              </Command.List>
            </Command>
          </div>
        </div>
      )}

      {showShortcuts && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 px-4 backdrop-blur-sm"
          onClick={() => setShowShortcuts(false)}
        >
          <div
            className="w-full max-w-md rounded-2xl border border-border bg-surface p-6 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-base font-semibold text-text">Keyboard Shortcuts</h2>
              <button
                type="button"
                onClick={() => setShowShortcuts(false)}
                aria-label="Close shortcuts dialog"
                className="rounded-lg p-1 text-text-muted hover:bg-surface-2 hover:text-text"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <div className="mt-4 space-y-2 text-xs">
              <div className="flex items-center justify-between border-b border-border py-2">
                <span className="text-text-muted">Open Command Palette</span>
                <kbd className="rounded border border-border bg-surface-2 px-2 py-0.5 font-mono">⌘ / Ctrl + K</kbd>
              </div>
              {NAV_COMMANDS.map((item) => (
                <div key={item.href} className="flex items-center justify-between border-b border-border/60 py-1.5 last:border-b-0">
                  <span className="text-text-muted">{item.label}</span>
                  <kbd className="rounded border border-border bg-surface-2 px-2 py-0.5 font-mono">{item.shortcut}</kbd>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
