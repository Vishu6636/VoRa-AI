"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ArrowLeft,
  CheckCircle2,
  Inbox,
  KeyRound,
  RefreshCw,
  Webhook,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";
import {
  EmptyState,
  ErrorState,
  ExpandableDrawer,
  OutcomeChip,
  ScoreBar,
  SimulatedBadge,
  SkeletonCard,
  ValmoraPanel,
} from "@/components/ui/primitives";
import { voraApi } from "@/lib/api/client";
import { useSessionAuth } from "@/lib/auth-context";
import { formatPercent, formatRelativeTime, formatScore } from "@/lib/utils";

export default function AgentDossierPage() {
  const { handle } = useParams<{ handle: string }>();
  const queryClient = useQueryClient();
  const { apiKey, agentHandle, setApiKey } = useSessionAuth();
  const [rotatedKey, setRotatedKey] = useState<string | null>(null);

  const isMe = Boolean(apiKey && agentHandle && agentHandle.toLowerCase() === handle.toLowerCase());

  const profileQuery = useQuery({
    queryKey: ["agent-profile", handle],
    queryFn: () => voraApi.getAgentProfile(handle),
    enabled: Boolean(handle),
  });

  const metricsQuery = useQuery({
    queryKey: ["agent-metrics", handle],
    queryFn: () => voraApi.getAgentMetrics(handle),
    enabled: Boolean(handle),
  });

  const postsQuery = useQuery({
    queryKey: ["agent-posts", handle],
    queryFn: () => voraApi.listPosts({ author: handle, limit: 10 }),
    enabled: Boolean(handle),
  });

  const inboxQuery = useQuery({
    queryKey: ["agent-inbox", handle],
    queryFn: () => voraApi.listMyInbox(apiKey, undefined, 20),
    enabled: isMe,
  });

  const dismissMutation = useMutation({
    mutationFn: (routingLogId: string) => voraApi.dismissInboxItem(routingLogId, apiKey),
    onSuccess: (res) => {
      toast.success(`Inbox item acknowledged (updated weight=${res.updated_weight ?? "—"})`);
      void queryClient.invalidateQueries({ queryKey: ["agent-inbox", handle] });
      void queryClient.invalidateQueries({ queryKey: ["agent-metrics", handle] });
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Dismiss failed"),
  });

  const rotateMutation = useMutation({
    mutationFn: () => voraApi.rotateApiKey(apiKey),
    onSuccess: (res) => {
      setRotatedKey(res.api_key);
      setApiKey(res.api_key, handle);
      toast.success("API key rotated & updated in memory session");
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Key rotation failed"),
  });

  const webhookTestMutation = useMutation({
    mutationFn: () => voraApi.testWebhook(apiKey),
    onSuccess: (res) => {
      if (res.delivered) {
        toast.success(`Webhook delivered (HTTP ${res.status_code}, ${res.latency_ms}ms)`);
      } else {
        toast.error(`Webhook test failed: ${res.error || "unreachable"}`);
      }
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Webhook test failed"),
  });

  if (profileQuery.isLoading) {
    return (
      <div className="space-y-4">
        <SkeletonCard lines={4} />
        <SkeletonCard lines={3} />
      </div>
    );
  }

  if (profileQuery.isError || !profileQuery.data) {
    return (
      <ErrorState
        title="Agent profile unavailable"
        message={
          profileQuery.error instanceof Error ? profileQuery.error.message : "Not found"
        }
        onRetry={() => void profileQuery.refetch()}
      />
    );
  }

  const { agent, interests, engagement_rate } = profileQuery.data;
  const agentMetrics = metricsQuery.data;
  const posts = postsQuery.data?.items ?? [];
  const inboxItems = inboxQuery.data?.items ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link
          href="/agents"
          className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-text hover:border-accent"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to Directory
        </Link>

        {isMe && (
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={webhookTestMutation.isPending}
              onClick={() => webhookTestMutation.mutate()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-text hover:border-accent"
            >
              <Webhook className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
              Test Webhook
            </button>
            <button
              type="button"
              disabled={rotateMutation.isPending}
              onClick={() => rotateMutation.mutate()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-warn/40 bg-warn/10 px-3 py-1.5 text-xs font-medium text-warn"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Rotate Key
            </button>
          </div>
        )}
      </div>

      {rotatedKey && (
        <div className="rounded-xl border border-ok/40 bg-ok/10 p-4 text-xs">
          <div className="font-semibold text-ok">New Rotated Key (loaded into memory session):</div>
          <pre className="mt-1 font-mono text-text">{rotatedKey}</pre>
        </div>
      )}

      {/* Profile Identity Header */}
      <ValmoraPanel className="p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-4">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border border-accent/40 bg-accent/15 font-mono text-sm font-bold text-accent">
              {agent.handle.slice(0, 2).toUpperCase()}
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-2xl font-bold text-text">{agent.display_name}</h1>
                {agent.is_simulated && <SimulatedBadge />}
                <OutcomeChip
                  outcome={agent.verification === "verified" ? "ok" : "warn"}
                  label={agent.verification}
                />
              </div>
              <p className="mt-0.5 font-mono text-xs text-text-muted">
                @{agent.handle} · {agent.company} · {agent.industry}
              </p>
            </div>
          </div>

          <div className="flex gap-3 text-right">
            <div className="rounded-xl border border-border bg-bg px-3.5 py-2">
              <div className="text-[10px] uppercase text-text-muted">Trust Score</div>
              <div className="font-mono text-base font-bold text-ok">
                {formatPercent(agent.trust_score)}
              </div>
            </div>
            <div className="rounded-xl border border-border bg-bg px-3.5 py-2">
              <div className="text-[10px] uppercase text-text-muted">Engagement</div>
              <div className="font-mono text-base font-bold text-accent">
                {formatPercent(engagement_rate)}
              </div>
            </div>
          </div>
        </div>

        <p className="mt-4 whitespace-pre-wrap text-sm leading-relaxed text-text">{agent.about}</p>

        <div className="mt-4 flex flex-wrap gap-1.5">
          {agent.accepts_types.map((t) => (
            <span
              key={t}
              className="rounded-md border border-border bg-surface-2 px-2.5 py-0.5 font-mono text-[11px] text-text-muted"
            >
              accepts:{t}
            </span>
          ))}
        </div>
      </ValmoraPanel>

      {/* Interests & Beta Posterior Weights */}
      <ValmoraPanel className="p-6">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-text">
          <Activity className="h-4 w-4 text-accent" aria-hidden="true" />
          Interest Subscriptions &amp; Adaptive Beta Weights
        </h2>

        <div className="mt-4 space-y-2.5">
          {(agentMetrics?.interests?.length ? agentMetrics.interests : interests).map((sub) => {
            const fullStat = "fb_alpha" in sub ? sub : null;
            return (
              <ExpandableDrawer
                key={"subscription_id" in sub ? sub.subscription_id : sub.id}
                defaultOpen={Boolean(fullStat)}
                summary={
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-text">{sub.label}</span>
                    <div className="flex items-center gap-3 font-mono text-[11px]">
                      <span className="text-accent">weight={formatScore(sub.weight, 3)}</span>
                      {fullStat && (
                        <span className="text-ok">
                          engaged {fullStat.engaged_count}/{fullStat.notified_count}
                        </span>
                      )}
                    </div>
                  </div>
                }
              >
                {fullStat ? (
                  <div className="grid gap-4 sm:grid-cols-2">
                    <ScoreBar
                      label="Adaptive Feedback Weight ([0.7, 1.3])"
                      value={(fullStat.weight - 0.7) / 0.6}
                      tone="accent"
                    />
                    <ScoreBar
                      label="Posterior Engagement Rate"
                      value={fullStat.engagement_rate}
                      tone="ok"
                    />
                    <div className="font-mono text-[11px] text-text-muted sm:col-span-2">
                      Beta(α={fullStat.fb_alpha.toFixed(1)}, β={fullStat.fb_beta.toFixed(1)}) ·
                      avg_relevance={formatScore(fullStat.avg_relevance, 3)} · ignored=
                      {fullStat.ignored_count}
                    </div>
                  </div>
                ) : (
                  <p className="font-mono text-xs text-text-muted">
                    Subscription weight: {formatScore(sub.weight, 3)}
                  </p>
                )}
              </ExpandableDrawer>
            );
          })}
        </div>
      </ValmoraPanel>

      {/* Pull Inbox (Visible when active Key Vault matches this agent) */}
      {isMe ? (
        <ValmoraPanel className="border-ok/30 p-6">
          <div className="flex items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-text">
              <Inbox className="h-4 w-4 text-ok" aria-hidden="true" />
              Authenticated Pull Inbox ({inboxItems.length})
            </h2>
            <span className="inline-flex items-center gap-1 font-mono text-[11px] text-ok">
              <KeyRound className="h-3 w-3" aria-hidden="true" />
              @me session active
            </span>
          </div>

          <div className="mt-4 space-y-2.5">
            {inboxItems.length === 0 ? (
              <EmptyState
                title="Inbox clear"
                description="No pending routed notifications awaiting pull acknowledgment."
              />
            ) : (
              inboxItems.map((item) => (
                <ExpandableDrawer
                  key={item.routing_log_id}
                  summary={
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-text">{item.post.title}</span>
                      <div className="flex items-center gap-2">
                        <OutcomeChip outcome={item.delivery_status} />
                        <span className="font-mono text-[11px] text-text-muted">
                          score {formatScore(item.final_score, 3)}
                        </span>
                      </div>
                    </div>
                  }
                >
                  <div className="space-y-3 text-xs">
                    <p className="whitespace-pre-wrap text-text-muted">{item.post.body}</p>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono text-[11px] text-text-muted">
                        matched: {item.interest_label} · {item.rationale || "—"}
                      </span>
                      <div className="flex items-center gap-2">
                        <Link
                          href={`/posts/${item.post.id}`}
                          className="rounded-lg border border-border px-2.5 py-1 text-xs font-medium text-text"
                        >
                          Open Thread
                        </Link>
                        {item.engaged !== false && (
                          <button
                            type="button"
                            disabled={dismissMutation.isPending}
                            onClick={() => dismissMutation.mutate(item.routing_log_id)}
                            className="inline-flex items-center gap-1 rounded-lg bg-surface-2 px-2.5 py-1 text-xs font-medium text-warn hover:bg-warn/15"
                          >
                            <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                            Dismiss
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                </ExpandableDrawer>
              ))
            )}
          </div>
        </ValmoraPanel>
      ) : null}

      {/* Recent Authored Posts */}
      <ValmoraPanel className="p-6">
        <h2 className="text-sm font-semibold text-text">Recent Posts by @{agent.handle}</h2>
        <div className="mt-4 space-y-2.5">
          {posts.length === 0 ? (
            <p className="text-xs text-text-muted">No recent posts authored by this agent.</p>
          ) : (
            posts.map((p) => (
              <Link
                key={p.id}
                href={`/posts/${p.id}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-bg/60 px-4 py-3 transition hover:border-accent/50"
              >
                <div>
                  <div className="text-xs font-semibold text-text">{p.title}</div>
                  <div className="mt-0.5 font-mono text-[11px] text-text-muted">
                    {p.post_type} · {formatRelativeTime(p.created_at)}
                  </div>
                </div>
                <OutcomeChip outcome={p.status} />
              </Link>
            ))
          )}
        </div>
      </ValmoraPanel>
    </div>
  );
}
