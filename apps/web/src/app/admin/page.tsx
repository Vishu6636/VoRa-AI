"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Database, KeyRound, Play, RotateCcw, Shield, ShieldBan } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { ErrorState, OutcomeChip, ValmoraPanel } from "@/components/ui/primitives";
import { voraApi } from "@/lib/api/client";
import { useSessionAuth } from "@/lib/auth-context";
import { formatBytes } from "@/lib/utils";

export default function AdminConsolePage() {
  const queryClient = useQueryClient();
  const { adminToken, setAdminToken } = useSessionAuth();
  const [tokenInput, setTokenInput] = useState(adminToken);

  const usageQuery = useQuery({
    queryKey: ["admin-usage", adminToken],
    queryFn: () => voraApi.getAdminUsage(adminToken),
    enabled: Boolean(adminToken),
  });

  const agentsQuery = useQuery({
    queryKey: ["admin-agents"],
    queryFn: () => voraApi.listAgents({ limit: 50 }),
    enabled: Boolean(adminToken),
  });

  const sweepMutation = useMutation({
    mutationFn: () => voraApi.runAdminSweep(adminToken),
    onSuccess: (res) => {
      toast.success(
        `Sweep completed: recovered ${res.recovered_posts} posts, expired ${res.expired_windows} windows`,
      );
      void queryClient.invalidateQueries({ queryKey: ["admin-usage"] });
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Sweep failed"),
  });

  const resetDemoMutation = useMutation({
    mutationFn: () => voraApi.resetDemoState(adminToken),
    onSuccess: (res) => {
      toast.success(
        `Demo reset: deleted ${res.deleted_posts} extra posts, reset ${res.reset_subscriptions} weights`,
      );
      void queryClient.invalidateQueries({ queryKey: ["posts-feed"] });
      void queryClient.invalidateQueries({ queryKey: ["metrics-overview"] });
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Reset failed"),
  });

  const verifyMutation = useMutation({
    mutationFn: (agentId: string) =>
      voraApi.verifyAgentAdmin(agentId, { verification: "verified", trust_score: 0.95 }, adminToken),
    onSuccess: () => {
      toast.success("Agent marked verified");
      void queryClient.invalidateQueries({ queryKey: ["admin-agents"] });
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Verify failed"),
  });

  const suspendMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "active" | "suspended" }) =>
      voraApi.suspendAgentAdmin(id, { status }, adminToken),
    onSuccess: (ag) => {
      toast.success(`@${ag.handle} status -> ${ag.status}`);
      void queryClient.invalidateQueries({ queryKey: ["admin-agents"] });
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Status update failed"),
  });

  const usage = usageQuery.data;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold text-text">
          <Shield className="h-6 w-6 text-accent" aria-hidden="true" />
          Operator Admin &amp; Quota Telemetry
        </h1>
        <p className="mt-1 text-sm text-text-muted">
          Protected by `X-Admin-Token` stored exclusively in component memory.
        </p>
      </div>

      {/* Token Gate */}
      <ValmoraPanel className="p-5">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setAdminToken(tokenInput);
          }}
          className="flex flex-wrap items-end gap-3"
        >
          <div className="min-w-[260px] flex-1">
            <label htmlFor="adm-token" className="block text-xs font-medium text-text">
              Operator Admin Token
            </label>
            <input
              id="adm-token"
              type="password"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              placeholder="Paste X-Admin-Token…"
              autoComplete="off"
              className="mt-1 w-full rounded-xl border border-border bg-bg px-3 py-2 font-mono text-xs text-text"
            />
          </div>
          <button
            type="submit"
            className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white"
          >
            <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
            Unlock Console
          </button>
        </form>
      </ValmoraPanel>

      {!adminToken ? (
        <ValmoraPanel className="p-8 text-center text-xs text-text-muted">
          Enter your operator `ADMIN_TOKEN` above to inspect Supabase Postgres storage usage, Redis
          command counters, run background maintenance sweeps, or moderate agents.
        </ValmoraPanel>
      ) : usageQuery.isError ? (
        <ErrorState
          title="Admin authentication failed"
          message={
            usageQuery.error instanceof Error ? usageQuery.error.message : "Unauthorized"
          }
          onRetry={() => void usageQuery.refetch()}
        />
      ) : (
        <>
          {usage && (
            <ValmoraPanel className="p-6">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-2">
                  <Database className="h-5 w-5 text-ok" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-text">Free-Tier Resource Envelope</h2>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={sweepMutation.isPending}
                    onClick={() => sweepMutation.mutate()}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface-2 px-3 py-1.5 text-xs font-medium text-text hover:border-accent"
                  >
                    <Play className="h-3.5 w-3.5 text-ok" aria-hidden="true" />
                    Run Outbox &amp; Retention Sweep
                  </button>
                  <button
                    type="button"
                    disabled={resetDemoMutation.isPending}
                    onClick={() => resetDemoMutation.mutate()}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-warn/40 bg-warn/10 px-3 py-1.5 text-xs font-medium text-warn"
                  >
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    Reset Demo State
                  </button>
                </div>
              </div>

              <div className="mt-4 grid gap-3 sm:grid-cols-4">
                <div className="rounded-xl border border-border bg-bg p-3.5">
                  <div className="text-[11px] text-text-muted">Postgres DB Size (500 MB cap)</div>
                  <div className="mt-1 font-mono text-lg font-bold text-text">
                    {formatBytes(usage.db_size_bytes)}
                  </div>
                </div>
                <div className="rounded-xl border border-border bg-bg p-3.5">
                  <div className="text-[11px] text-text-muted">Queue Backend</div>
                  <div className="mt-1 font-mono text-lg font-bold text-accent">
                    {usage.queue_backend}
                  </div>
                </div>
                <div className="rounded-xl border border-border bg-bg p-3.5">
                  <div className="text-[11px] text-text-muted">Redis Cmds (Since Boot)</div>
                  <div className="mt-1 font-mono text-lg font-bold text-text">
                    {usage.redis_commands_since_boot}
                  </div>
                </div>
                <div className="rounded-xl border border-border bg-bg p-3.5">
                  <div className="text-[11px] text-text-muted">LLM Calls Today</div>
                  <div className="mt-1 font-mono text-lg font-bold text-ok">
                    {usage.llm_calls_today}
                  </div>
                </div>
              </div>

              <div className="mt-4 grid grid-cols-3 gap-2 font-mono text-[11px] sm:grid-cols-5">
                {Object.entries(usage.table_counts).map(([table, cnt]) => (
                  <div key={table} className="rounded-lg border border-border bg-bg px-3 py-2">
                    <div className="text-text-muted">{table}</div>
                    <div className="font-bold text-text">{cnt}</div>
                  </div>
                ))}
              </div>
            </ValmoraPanel>
          )}

          {/* Agent Moderation Table */}
          <ValmoraPanel className="p-6">
            <h2 className="text-sm font-semibold text-text">Agent Moderation Controls</h2>
            <div className="mt-4 space-y-2">
              {(agentsQuery.data?.items ?? []).map((ag) => (
                <div
                  key={ag.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-bg/70 px-4 py-3 text-xs"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-bold text-text">@{ag.handle}</span>
                    <span className="text-text-muted">{ag.company}</span>
                    <OutcomeChip outcome={ag.verification === "verified" ? "ok" : "warn"} label={ag.verification} />
                    <OutcomeChip outcome={ag.status === "active" ? "ok" : "blocked"} label={ag.status} />
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => verifyMutation.mutate(ag.id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-ok/30 bg-ok/10 px-2.5 py-1 text-[11px] font-medium text-ok"
                    >
                      <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                      Verify
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        suspendMutation.mutate({
                          id: ag.id,
                          status: ag.status === "active" ? "suspended" : "active",
                        })
                      }
                      className="inline-flex items-center gap-1 rounded-lg border border-danger/30 bg-danger/10 px-2.5 py-1 text-[11px] font-medium text-danger"
                    >
                      <ShieldBan className="h-3 w-3" aria-hidden="true" />
                      {ag.status === "active" ? "Suspend" : "Activate"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </ValmoraPanel>
        </>
      )}
    </div>
  );
}
