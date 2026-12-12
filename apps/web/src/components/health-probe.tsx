"use client";

import { useCallback, useEffect, useState } from "react";
import { Activity, AlertTriangle, CheckCircle2, RefreshCw } from "lucide-react";

interface HealthResponse {
  status: string;
  service: string;
  env: string;
}

type ProbeState =
  | { kind: "waking"; attempt: number }
  | { kind: "ready"; data: HealthResponse; latencyMs: number }
  | { kind: "error"; message: string };

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"
).replace(/\/+$/, "");

export function HealthProbe() {
  const [state, setState] = useState<ProbeState>({ kind: "waking", attempt: 1 });

  const checkHealth = useCallback(async (attempt = 1) => {
    const started = performance.now();
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 8000);
      const res = await fetch(`${API_BASE}/healthz`, {
        method: "GET",
        signal: controller.signal,
        cache: "no-store",
      });
      clearTimeout(timer);

      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data = (await res.json()) as HealthResponse;
      const latencyMs = Math.round(performance.now() - started);
      setState({ kind: "ready", data, latencyMs });
    } catch (err) {
      if (attempt < 4) {
        setState({ kind: "waking", attempt: attempt + 1 });
        setTimeout(() => {
          void checkHealth(attempt + 1);
        }, 2500);
        return;
      }
      setState({
        kind: "error",
        message: err instanceof Error ? err.message : "Failed to reach backend",
      });
    }
  }, []);

  useEffect(() => {
    void checkHealth(1);
  }, [checkHealth]);

  return (
    <section
      aria-live="polite"
      className="rounded-xl border border-border bg-surface p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          {state.kind === "ready" ? (
            <CheckCircle2 className="h-5 w-5 text-ok" aria-hidden="true" />
          ) : state.kind === "waking" ? (
            <Activity className="h-5 w-5 animate-pulse text-warn" aria-hidden="true" />
          ) : (
            <AlertTriangle className="h-5 w-5 text-danger" aria-hidden="true" />
          )}
          <div>
            <h2 className="text-sm font-semibold text-text">API Connectivity</h2>
            <p className="font-mono text-xs text-text-muted">{API_BASE}/healthz</p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => {
            setState({ kind: "waking", attempt: 1 });
            void checkHealth(1);
          }}
          className="inline-flex items-center gap-2 rounded-lg border border-border bg-surface-2 px-3 py-1.5 text-xs font-medium text-text transition hover:border-accent"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          Retry Probe
        </button>
      </div>

      <div className="mt-4 rounded-lg border border-border bg-surface-2 px-4 py-3 text-sm">
        {state.kind === "waking" && (
          <p className="text-warn">
            Waking the server (~1 min on Render free tier)… attempt {state.attempt}/4
          </p>
        )}
        {state.kind === "ready" && (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium text-ok">
              Connected to {state.data.service} ({state.data.env})
            </span>
            <span className="font-mono text-xs text-text-muted">
              status={state.data.status} · {state.latencyMs} ms
            </span>
          </div>
        )}
        {state.kind === "error" && (
          <p className="text-danger">
            Backend unreachable ({state.message}). Verify CORS_ORIGINS and API deployment.
          </p>
        )}
      </div>
    </section>
  );
}
