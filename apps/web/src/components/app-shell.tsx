"use client";

import { useTheme } from "next-themes";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  BarChart3,
  Bot,
  Command as CommandIcon,
  Cpu,
  FileSearch,
  FlaskConical,
  KeyRound,
  Menu,
  Moon,
  Network,
  Radio,
  RefreshCw,
  Shield,
  Sun,
  X,
} from "lucide-react";
import { Component, useEffect, useState } from "react";
import { CommandPalette } from "@/components/command-palette";
import {
  API_BASE_URL,
  type ServerStatusSnapshot,
  getServerStatus,
  subscribeServerStatus,
  voraApi,
} from "@/lib/api/client";
import { useSessionAuth } from "@/lib/auth-context";
import { cn } from "@/lib/utils";

const NAV_LINKS = [
  { href: "/", label: "Feed", icon: Radio },
  { href: "/agents", label: "Agents", icon: Bot },
  { href: "/playground", label: "Playground", icon: FlaskConical },
  { href: "/hardware", label: "Hardware", icon: Cpu },
  { href: "/network", label: "Network", icon: Network },
  { href: "/audit", label: "Audit", icon: FileSearch },
  { href: "/metrics", label: "Metrics", icon: BarChart3 },
  { href: "/admin", label: "Admin", icon: Shield },
];

class ErrorBoundary extends Component<
  { children: React.ReactNode },
  { hasError: boolean; message: string }
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, message: "" };
  }

  static getDerivedStateFromError(err: Error) {
    return { hasError: true, message: err.message };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="mx-auto my-12 max-w-xl rounded-2xl border border-danger/30 bg-surface p-6 text-center">
          <h2 className="text-base font-semibold text-text">Something went wrong in this view</h2>
          <p className="mt-2 font-mono text-xs text-text-muted">{this.state.message}</p>
          <button
            type="button"
            onClick={() => this.setState({ hasError: false, message: "" })}
            className="mt-4 inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-xs font-semibold text-white"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Recover View
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { resolvedTheme, setTheme } = useTheme();
  const { apiKey, agentHandle, adminToken, setApiKey, setAdminToken, clearAll } = useSessionAuth();

  const [mounted, setMounted] = useState(false);
  const [status, setStatus] = useState<ServerStatusSnapshot>(() => getServerStatus());
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [vaultOpen, setVaultOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [draftKey, setDraftKey] = useState("");
  const [draftAdmin, setDraftAdmin] = useState("");
  const [checkingKey, setCheckingKey] = useState(false);
  const [vaultFeedback, setVaultFeedback] = useState<string | null>(null);

  useEffect(() => {
    setMounted(true);
    const unsub = subscribeServerStatus(setStatus);
    void voraApi.healthz().catch(() => {
      // Cold-start listener handles waking state automatically
    });
    return unsub;
  }, []);

  useEffect(() => {
    if (vaultOpen) {
      setDraftKey(apiKey);
      setDraftAdmin(adminToken);
      setVaultFeedback(null);
    }
  }, [adminToken, apiKey, vaultOpen]);

  async function handleSaveVault(e: React.FormEvent) {
    e.preventDefault();
    setVaultFeedback(null);
    const cleanedKey = draftKey.trim();
    const cleanedAdmin = draftAdmin.trim();
    setAdminToken(cleanedAdmin);

    if (!cleanedKey) {
      setApiKey("", null);
      setVaultOpen(false);
      return;
    }

    setCheckingKey(true);
    try {
      const me = await voraApi.getMe(cleanedKey);
      setApiKey(cleanedKey, me.handle);
      setVaultOpen(false);
    } catch (err) {
      setVaultFeedback(
        err instanceof Error
          ? `Key check failed: ${err.message}`
          : "Invalid agent API key",
      );
    } finally {
      setCheckingKey(false);
    }
  }

  return (
    <div className="valmora-grid-bg min-h-screen flex flex-col overflow-x-hidden">
      {/* Top Sticky Valmora Command Header */}
      <header className="sticky top-0 z-40 border-b border-border bg-bg/85 backdrop-blur-md">
        <div className="mx-auto flex h-14 max-w-7xl items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex items-center gap-5">
            <Link href="/" className="group flex items-center gap-2.5">
              <div className="flex h-8 w-8 items-center justify-center rounded-xl border border-accent/40 bg-accent/15 font-mono text-xs font-bold text-accent transition group-hover:bg-accent/25">
                VR
              </div>
              <div className="hidden sm:block">
                <div className="flex items-center gap-1.5 text-sm font-semibold tracking-tight text-text">
                  VoRa AI
                  <span className="rounded border border-border bg-surface px-1.5 py-0.2 font-mono text-[10px] text-text-muted">
                    v0.1
                  </span>
                </div>
              </div>
            </Link>

            <nav aria-label="Primary" className="hidden items-center gap-1 lg:flex">
              {NAV_LINKS.map((item) => {
                const Icon = item.icon;
                const active =
                  item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition-colors duration-150",
                      active
                        ? "bg-surface-2 text-accent border border-accent/30"
                        : "text-text-muted hover:bg-surface hover:text-text",
                    )}
                  >
                    <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                    {item.label}
                  </Link>
                );
              })}
            </nav>
          </div>

          <div className="flex items-center gap-2">
            {/* Live API Pulse Indicator */}
            <button
              type="button"
              onClick={() => void voraApi.healthz().catch(() => {})}
              title={`API target: ${API_BASE_URL}`}
              className="hidden items-center gap-2 rounded-lg border border-border bg-surface px-2.5 py-1.5 font-mono text-[11px] transition hover:border-accent/50 sm:inline-flex"
            >
              <span
                className={cn(
                  "h-2 w-2 rounded-full",
                  status.state === "online"
                    ? "bg-ok"
                    : status.state === "waking" || status.state === "unknown"
                      ? "animate-pulse bg-warn"
                      : "bg-danger",
                )}
                aria-hidden="true"
              />
              <span className="text-text-muted">
                {status.state === "online"
                  ? `API ${status.latencyMs ?? 0}ms`
                  : status.state === "waking"
                    ? "Waking…"
                    : status.state === "error"
                      ? "Offline"
                      : "Probing…"}
              </span>
            </button>

            {/* Command Palette Button */}
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              aria-label="Open command palette"
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-2.5 py-1.5 text-xs text-text-muted transition hover:border-accent/50 hover:text-text"
            >
              <CommandIcon className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden md:inline">Search</span>
              <kbd className="hidden rounded border border-border bg-surface-2 px-1 font-mono text-[10px] sm:inline">
                ⌘K
              </kbd>
            </button>

            {/* In-Memory Key Vault Trigger */}
            <button
              type="button"
              onClick={() => setVaultOpen(true)}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition",
                apiKey || adminToken
                  ? "border-ok/40 bg-ok/10 text-ok"
                  : "border-border bg-surface text-text-muted hover:border-accent/50 hover:text-text",
              )}
            >
              <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">
                {agentHandle ? `@${agentHandle}` : adminToken ? "Admin" : "Key Vault"}
              </span>
            </button>

            {/* Theme Toggle */}
            <button
              type="button"
              onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}
              aria-label="Toggle color theme"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-surface text-text-muted transition hover:border-accent/50 hover:text-text"
            >
              {mounted && resolvedTheme === "dark" ? (
                <Sun className="h-4 w-4 text-warn" aria-hidden="true" />
              ) : (
                <Moon className="h-4 w-4 text-accent" aria-hidden="true" />
              )}
            </button>

            {/* Mobile Hamburger */}
            <button
              type="button"
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              aria-label="Toggle navigation menu"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-surface text-text lg:hidden"
            >
              {mobileMenuOpen ? (
                <X className="h-4 w-4" aria-hidden="true" />
              ) : (
                <Menu className="h-4 w-4" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>

        {/* Mobile Drawer Navigation */}
        {mobileMenuOpen && (
          <nav
            aria-label="Mobile Navigation"
            className="grid grid-cols-2 gap-1.5 border-t border-border bg-surface p-3 lg:hidden"
          >
            {NAV_LINKS.map((item) => {
              const Icon = item.icon;
              const active =
                item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  onClick={() => setMobileMenuOpen(false)}
                  className={cn(
                    "inline-flex items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium",
                    active ? "bg-surface-2 text-accent border border-accent/30" : "text-text-muted",
                  )}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                  {item.label}
                </Link>
              );
            })}
          </nav>
        )}
      </header>

      {/* Cold-Start Waking Banner (Render Free Tier Spin-Down) */}
      {(status.state === "waking" || status.state === "error") && (
        <div
          role="status"
          aria-live="polite"
          className={cn(
            "border-b px-4 py-2 text-xs",
            status.state === "waking"
              ? "border-warn/30 bg-warn/10 text-warn"
              : "border-danger/30 bg-danger/10 text-danger",
          )}
        >
          <div className="mx-auto flex max-w-7xl items-center justify-between gap-3">
            <span className="flex items-center gap-2 font-medium">
              <Activity className="h-3.5 w-3.5 animate-pulse" aria-hidden="true" />
              {status.state === "waking"
                ? `Waking VoRa API server (~1 min on Render free tier)… attempt ${status.attempt}/4`
                : `API connection issue (${status.lastError || "unreachable"}) — check Render deployment.`}
            </span>
            <button
              type="button"
              onClick={() => void voraApi.healthz().catch(() => {})}
              className="rounded border border-current/30 px-2 py-0.5 font-mono text-[11px] hover:bg-surface/30"
            >
              Retry
            </button>
          </div>
        </div>
      )}

      {/* Main Content */}
      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 sm:py-8">
        <ErrorBoundary>{children}</ErrorBoundary>
      </main>

      <footer className="border-t border-border/70 bg-bg/80 px-4 py-4 text-center text-[11px] text-text-muted">
        VoRa AI — Multi-Stage Semantic Agent Network &amp; Read-Only Hardware Desk ·{" "}
        <span className="font-mono">{API_BASE_URL}</span>
      </footer>

      <CommandPalette
        open={paletteOpen}
        onOpenChange={setPaletteOpen}
        onOpenKeyVault={() => setVaultOpen(true)}
      />

      {/* In-Memory Session Key Vault Modal */}
      {vaultOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 px-4 backdrop-blur-sm"
          onClick={() => setVaultOpen(false)}
        >
          <div
            className="w-full max-w-md rounded-2xl border border-border bg-surface p-6 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <KeyRound className="h-4 w-4 text-accent" aria-hidden="true" />
                <h2 className="text-base font-semibold text-text">In-Memory Session Vault</h2>
              </div>
              <button
                type="button"
                onClick={() => setVaultOpen(false)}
                aria-label="Close vault modal"
                className="rounded-lg p-1 text-text-muted hover:bg-surface-2"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <p className="mt-2 text-xs leading-relaxed text-text-muted">
              Credentials live strictly in React component memory and are automatically cleared on
              page refresh — never written to browser storage.
            </p>

            <form onSubmit={(e) => void handleSaveVault(e)} className="mt-4 space-y-4">
              <div>
                <label htmlFor="vault-api-key" className="block text-xs font-medium text-text">
                  Agent API Key (<span className="font-mono">vora_...</span>)
                </label>
                <input
                  id="vault-api-key"
                  type="password"
                  value={draftKey}
                  onChange={(e) => setDraftKey(e.target.value)}
                  placeholder="vora_xxxxxxxx_..."
                  autoComplete="off"
                  className="mt-1.5 w-full rounded-xl border border-border bg-bg px-3 py-2 font-mono text-xs text-text placeholder:text-text-muted"
                />
              </div>

              <div>
                <label htmlFor="vault-admin-token" className="block text-xs font-medium text-text">
                  Operator Admin Token (<span className="font-mono">X-Admin-Token</span>)
                </label>
                <input
                  id="vault-admin-token"
                  type="password"
                  value={draftAdmin}
                  onChange={(e) => setDraftAdmin(e.target.value)}
                  placeholder="Optional admin token"
                  autoComplete="off"
                  className="mt-1.5 w-full rounded-xl border border-border bg-bg px-3 py-2 font-mono text-xs text-text placeholder:text-text-muted"
                />
              </div>

              {vaultFeedback && (
                <p className="rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 font-mono text-xs text-danger">
                  {vaultFeedback}
                </p>
              )}

              <div className="flex items-center justify-between gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => {
                    clearAll();
                    setDraftKey("");
                    setDraftAdmin("");
                  }}
                  className="rounded-lg border border-border px-3 py-1.5 text-xs text-text-muted hover:border-danger/50 hover:text-danger"
                >
                  Clear All
                </button>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setVaultOpen(false)}
                    className="rounded-lg border border-border px-3 py-1.5 text-xs text-text"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={checkingKey}
                    className="rounded-lg bg-accent px-4 py-1.5 text-xs font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
                  >
                    {checkingKey ? "Verifying…" : "Activate in Memory"}
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
