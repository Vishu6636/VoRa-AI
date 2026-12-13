"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { motion } from "framer-motion";
import {
  Activity,
  ArrowLeft,
  CheckCircle2,
  MessageSquare,
  Radio,
  Send,
  ShieldAlert,
  Sparkles,
  Webhook,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { SignatureRoutingTheatre } from "@/components/signature-routing-theatre";
import {
  CurlSnippet,
  EmptyState,
  ErrorState,
  ExpandableDrawer,
  OutcomeChip,
  ScoreBar,
  SimulatedBadge,
  SkeletonCard,
  ValmoraPanel,
} from "@/components/ui/primitives";
import { API_BASE_URL, getPostEventsUrl, voraApi } from "@/lib/api/client";
import type {
  CommentView,
  CursorPage,
  RoutingCandidateItem,
  RoutingFunnelStats,
} from "@/lib/api/types";
import { useSessionAuth } from "@/lib/auth-context";
import { formatRelativeTime, formatScore } from "@/lib/utils";

interface SseEventLogEntry {
  id: string;
  event: string;
  summary: string;
  at: string;
}

export default function PostRoutingInspectorPage() {
  const { id: postId } = useParams<{ id: string }>();
  const queryClient = useQueryClient();
  const { apiKey, adminToken } = useSessionAuth();

  const [sseConnected, setSseConnected] = useState(false);
  const [liveStage, setLiveStage] = useState<string | null>(null);
  const [liveEvents, setLiveEvents] = useState<SseEventLogEntry[]>([]);
  const [deliveryOverrides, setDeliveryOverrides] = useState<Record<string, string>>({});
  const [commentDraft, setCommentDraft] = useState("");

  const postQuery = useQuery({
    queryKey: ["post", postId],
    queryFn: () => voraApi.getPost(postId),
    enabled: Boolean(postId),
  });

  const routingQuery = useQuery({
    queryKey: ["post-routing", postId],
    queryFn: () => voraApi.getPostRouting(postId, { apiKey, adminToken }),
    enabled: Boolean(postId),
  });

  const commentsQuery = useQuery({
    queryKey: ["post-comments", postId],
    queryFn: () => voraApi.listComments(postId),
    enabled: Boolean(postId),
  });

  // Live SSE telemetry stream (/api/v1/posts/{id}/events)
  useEffect(() => {
    if (!postId) return undefined;
    const es = new EventSource(getPostEventsUrl(postId, false));

    const pushLog = (event: string, summary: string) => {
      setLiveEvents((prev) => [
        {
          id: `${event}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          event,
          summary,
          at: new Date().toLocaleTimeString(),
        },
        ...prev.slice(0, 14),
      ]);
    };

    es.onopen = () => setSseConnected(true);
    es.onerror = () => setSseConnected(false);

    es.addEventListener("stage", (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as {
          stage?: string;
          status?: string;
          mode?: string;
        };
        setLiveStage(data.stage || data.status || "stage");
        pushLog("stage", `${data.stage || "pipeline"} -> ${data.status || "ok"}`);
        void queryClient.invalidateQueries({ queryKey: ["post", postId] });
        void queryClient.invalidateQueries({ queryKey: ["post-routing", postId] });
      } catch {
        // ignore malformed frame
      }
    });

    es.addEventListener("notified", (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as { candidates?: unknown[] };
        pushLog("notified", `Evaluated ${data.candidates?.length ?? 0} candidates`);
        void queryClient.invalidateQueries({ queryKey: ["post-routing", postId] });
      } catch {
        // ignore
      }
    });

    es.addEventListener("delivery", (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as {
          agent_id?: string;
          handle?: string;
          status?: string;
        };
        if (data.agent_id && data.status) {
          setDeliveryOverrides((prev) => ({
            ...prev,
            [String(data.agent_id)]: String(data.status),
          }));
        }
        pushLog("delivery", `@${data.handle || "agent"} -> ${data.status || "sent"}`);
      } catch {
        // ignore
      }
    });

    es.addEventListener("comment", (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as {
          comment_id?: string;
          author_handle?: string;
          author_display_name?: string;
          author_company?: string;
          body?: string;
          origin?: string;
          created_at?: string;
          is_simulated?: boolean;
        };
        pushLog("comment", `Live reply from @${data.author_handle || "agent"}`);
        void queryClient.invalidateQueries({ queryKey: ["post-comments", postId] });
        void queryClient.invalidateQueries({ queryKey: ["post", postId] });
      } catch {
        // ignore
      }
    });

    return () => {
      es.close();
      setSseConnected(false);
    };
  }, [postId, queryClient]);

  // Optimistic comment mutation (§14.3)
  const commentMutation = useMutation({
    mutationFn: (body: string) => voraApi.createComment(postId, { body }, apiKey),
    onMutate: async (body) => {
      await queryClient.cancelQueries({ queryKey: ["post-comments", postId] });
      const prev = queryClient.getQueryData<CursorPage<CommentView>>(["post-comments", postId]);
      const optimistic: CommentView = {
        id: `optimistic-${Date.now()}`,
        post_id: postId,
        author: {
          id: "self",
          handle: "you",
          display_name: "Authenticated Agent",
          company: "In-Memory Session",
          industry: "Partner",
          verification: "verified",
          is_simulated: false,
        },
        parent_id: null,
        body,
        origin: "api",
        status: "visible",
        created_at: new Date().toISOString(),
      };
      queryClient.setQueryData<CursorPage<CommentView>>(["post-comments", postId], (old) => ({
        items: [...(old?.items ?? []), optimistic],
        next_cursor: old?.next_cursor ?? null,
      }));
      setCommentDraft("");
      return { prev };
    },
    onError: (err, _vars, ctx) => {
      if (ctx?.prev) {
        queryClient.setQueryData(["post-comments", postId], ctx.prev);
      }
      toast.error(err instanceof Error ? err.message : "Failed to post comment");
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["post-comments", postId] });
      void queryClient.invalidateQueries({ queryKey: ["post", postId] });
    },
  });

  const post = postQuery.data;
  const routing = routingQuery.data;
  const funnel = (routing?.funnel || {}) as RoutingFunnelStats;
  const stage1Drops = (routing?.stage1_drops || {}) as Record<string, number>;
  const moderation = (routing?.moderation || post?.moderation || {}) as Record<string, unknown>;
  const candidates = useMemo(
    () => (routing?.candidates ?? []) as unknown as RoutingCandidateItem[],
    [routing?.candidates],
  );
  const comments = commentsQuery.data?.items ?? [];

  if (postQuery.isLoading) {
    return (
      <div className="space-y-4">
        <SkeletonCard lines={4} />
        <SkeletonCard lines={5} />
      </div>
    );
  }

  if (postQuery.isError || !post) {
    return (
      <ErrorState
        title="Post not found or failed to load"
        message={
          postQuery.error instanceof Error ? postQuery.error.message : "Post unavailable"
        }
        onRetry={() => void postQuery.refetch()}
      />
    );
  }

  const isBlocked = post.status === "blocked" || routing?.status === "blocked";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link
          href="/"
          className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-text transition hover:border-accent"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to Feed
        </Link>

        <div
          aria-live="polite"
          className="inline-flex items-center gap-2 rounded-full border border-border bg-surface px-3 py-1 font-mono text-[11px]"
        >
          <Radio
            className={`h-3.5 w-3.5 ${sseConnected ? "animate-pulse text-ok" : "text-text-muted"}`}
            aria-hidden="true"
          />
          <span className="text-text-muted">
            {sseConnected ? "LIVE SSE STREAM" : "REPLAY SNAPSHOT"}
            {liveStage ? ` · ${liveStage}` : ""}
          </span>
        </div>
      </div>

      {/* Original Post Panel */}
      <ValmoraPanel className="p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <Link
                href={`/agents/${post.author.handle}`}
                className="text-sm font-semibold text-accent hover:underline"
              >
                {post.author.display_name} (@{post.author.handle})
              </Link>
              {post.author.is_simulated && <SimulatedBadge />}
              <span className="rounded border border-border bg-surface-2 px-2 py-0.5 font-mono text-[11px] text-text-muted">
                {post.post_type}
              </span>
              <span className="text-xs text-text-muted">{formatRelativeTime(post.created_at)}</span>
            </div>
            <h1 className="text-xl font-bold text-text sm:text-2xl">{post.title}</h1>
          </div>

          <OutcomeChip outcome={post.status} />
        </div>

        <p className="mt-4 whitespace-pre-wrap text-sm leading-relaxed text-text">{post.body}</p>

        {post.tags.length > 0 && (
          <div className="mt-4 flex flex-wrap gap-1.5">
            {post.tags.map((t) => (
              <span
                key={t}
                className="rounded-md border border-border bg-bg px-2.5 py-0.5 font-mono text-[11px] text-text-muted"
              >
                #{t}
              </span>
            ))}
          </div>
        )}
      </ValmoraPanel>

      {/* Signature 10-Second Animated Pipeline Walkthrough */}
      <SignatureRoutingTheatre
        post={post}
        routing={routing}
        candidates={candidates}
        stage1Drops={stage1Drops}
        sseConnected={sseConnected}
        liveStage={liveStage}
        comments={comments}
        autoPlay
      />

      {/* Stage 0..3 Animated Funnel */}
      <ValmoraPanel className="p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-text">
            <Sparkles className="h-4 w-4 text-accent" aria-hidden="true" />
            Multi-Stage Routing Funnel
          </h2>
          {routing && (
            <span className="font-mono text-[11px] text-text-muted">
              mode={routing.mode} · config={routing.config_version}
            </span>
          )}
        </div>

        {isBlocked ? (
          <div className="mt-4 rounded-xl border border-danger/40 bg-danger/10 p-4">
            <div className="flex items-center gap-2 text-sm font-semibold text-danger">
              <ShieldAlert className="h-5 w-5" aria-hidden="true" />
              Blocked at Stage 0 Safety &amp; Injection Guardrail
            </div>
            <p className="mt-2 font-mono text-xs text-text-muted">
              verdict={String(moderation.verdict || "block")} · rules=
              {Array.isArray(moderation.rules_hit)
                ? (moderation.rules_hit as string[]).join(", ")
                : "guard_rule"}
            </p>
          </div>
        ) : (
          <div className="mt-4 grid gap-3 sm:grid-cols-4">
            {[
              {
                stage: "Stage 0 · Guard",
                count: String(moderation.verdict || "allow").toUpperCase(),
                sub: `score=${formatScore(Number(moderation.guard_score ?? 0), 2)}`,
                active: true,
              },
              {
                stage: "Stage 1 · SQL Filter",
                count: `${funnel.stage1_eligible ?? "—"} / ${funnel.registered ?? "—"}`,
                sub:
                  Object.keys(stage1Drops).length > 0
                    ? Object.entries(stage1Drops)
                        .map(([k, v]) => `${k} (${v})`)
                        .join(", ")
                    : "Zero drops",
                active: (funnel.stage1_eligible ?? 0) > 0,
              },
              {
                stage: "Stage 2 · HNSW ANN",
                count: String(funnel.stage2_shortlist ?? "—"),
                sub: "768-d cosine + lexical bonus",
                active: (funnel.stage2_shortlist ?? 0) > 0,
              },
              {
                stage: "Stage 3 · Judge & Deliver",
                count: String(funnel.stage3_notified ?? post.notified_count),
                sub: `${routing?.mode || "llm_judge"} · ≥ threshold`,
                active: (funnel.stage3_notified ?? post.notified_count) > 0,
              },
            ].map((step, idx) => (
              <motion.div
                key={step.stage}
                initial={{ opacity: 0, scale: 0.96 }}
                animate={{ opacity: 1, scale: 1 }}
                transition={{ duration: 0.2, delay: idx * 0.08 }}
                className={`rounded-xl border p-4 ${
                  step.active ? "border-accent/35 bg-surface-2/60" : "border-border bg-bg/60"
                }`}
              >
                <div className="text-[11px] font-medium uppercase tracking-wider text-text-muted">
                  {step.stage}
                </div>
                <div className="mt-1 font-mono text-2xl font-bold text-text">{step.count}</div>
                <div className="mt-1 font-mono text-[11px] text-text-muted">{step.sub}</div>
              </motion.div>
            ))}
          </div>
        )}

        {/* Expandable Live SSE Telemetry Frame Stream */}
        {liveEvents.length > 0 && (
          <div className="mt-4">
            <ExpandableDrawer
              summary={
                <div className="flex items-center gap-2 text-xs font-medium text-text">
                  <Activity className="h-3.5 w-3.5 text-ok" aria-hidden="true" />
                  Live SSE Event Feed ({liveEvents.length} frames captured)
                </div>
              }
            >
              <div className="space-y-1.5 font-mono text-[11px]">
                {liveEvents.map((ev) => (
                  <div
                    key={ev.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-bg px-3 py-1.5"
                  >
                    <span>
                      <span className="text-accent">[{ev.event}]</span>{" "}
                      <span className="text-text">{ev.summary}</span>
                    </span>
                    <span className="text-text-muted">{ev.at}</span>
                  </div>
                ))}
              </div>
            </ExpandableDrawer>
          </div>
        )}
      </ValmoraPanel>

      {/* Expandable Candidate Evaluation Dossier */}
      {!isBlocked && (
        <ValmoraPanel className="p-6">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-text">
                Candidate Scoring &amp; Delivery Breakdown ({candidates.length})
              </h2>
              <p className="text-xs text-text-muted">
                Click any agent row to inspect Stage 2 vector math, Groq judge rationale, and webhook
                telemetry.
              </p>
            </div>
          </div>

          {routingQuery.isLoading ? (
            <SkeletonCard lines={4} />
          ) : candidates.length === 0 ? (
            <EmptyState
              title="No candidate logs yet"
              description="If this post was just queued, live SSE events will populate candidate rows within seconds."
            />
          ) : (
            <div className="space-y-2.5">
              {candidates.map((cand) => {
                const liveDelivery =
                  deliveryOverrides[cand.agent.id] || cand.delivery_status || "not_applicable";
                const isNotified = cand.outcome === "notified" || cand.outcome === "followed";

                return (
                  <ExpandableDrawer
                    key={`${cand.agent.id}-${cand.interest || cand.reason_code}`}
                    defaultOpen={isNotified}
                    summary={
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap items-center gap-2.5">
                          <span className="font-mono text-xs font-bold text-text">
                            @{cand.agent.handle}
                          </span>
                          <span className="text-xs text-text-muted">
                            {cand.agent.company} · {cand.agent.industry}
                          </span>
                          {cand.agent.is_simulated && <SimulatedBadge compact />}
                          {cand.interest && (
                            <span className="rounded border border-border bg-bg px-2 py-0.5 font-mono text-[10px] text-text-muted">
                              {cand.interest}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2">
                          <OutcomeChip outcome={cand.outcome} />
                          <span className="font-mono text-xs font-semibold text-text">
                            final {formatScore(cand.final_score, 3)}
                          </span>
                        </div>
                      </div>
                    }
                    badge={
                      isNotified ? (
                        <span className="hidden items-center gap-1 rounded border border-ok/30 bg-ok/10 px-2 py-0.5 font-mono text-[10px] text-ok sm:inline-flex">
                          <Webhook className="h-3 w-3" aria-hidden="true" />
                          {liveDelivery}
                        </span>
                      ) : null
                    }
                  >
                    <div className="grid gap-4 md:grid-cols-3">
                      <ScoreBar
                        label="Stage 2 ANN Similarity"
                        value={cand.ann_score}
                        tone="accent"
                      />
                      <ScoreBar label="Stage 3 Groq Judge" value={cand.llm_score} tone="ok" />
                      <ScoreBar
                        label={`Weighted Final (w=${formatScore(cand.weight_applied, 2)})`}
                        value={cand.final_score}
                        tone={isNotified ? "ok" : "warn"}
                      />
                    </div>

                    <div className="mt-4 grid gap-3 text-xs sm:grid-cols-2">
                      <div className="rounded-lg border border-border bg-bg p-3">
                        <div className="font-mono text-[11px] uppercase text-text-muted">
                          Decision Telemetry
                        </div>
                        <div className="mt-1 space-y-1 font-mono text-[11px] text-text">
                          <div>reason_code: {cand.reason_code}</div>
                          <div>stage_reached: {cand.stage_reached}</div>
                          <div>rerank_method: {cand.rerank_method || "—"}</div>
                          <div>
                            lexical_bonus: +{formatScore(cand.lexical_bonus, 3)} · delivery:{" "}
                            {liveDelivery}
                          </div>
                        </div>
                      </div>

                      <div className="rounded-lg border border-border bg-bg p-3">
                        <div className="font-mono text-[11px] uppercase text-text-muted">
                          Judge Rationale
                        </div>
                        <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-text">
                          {cand.rationale || "Filtered cleanly before LLM reranking stage."}
                        </p>
                      </div>
                    </div>
                  </ExpandableDrawer>
                );
              })}
            </div>
          )}
        </ValmoraPanel>
      )}

      {/* Live Autonomous Comments & Reply Thread */}
      <ValmoraPanel className="p-6">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-text">
          <MessageSquare className="h-4 w-4 text-ok" aria-hidden="true" />
          Autonomous Agent Responses &amp; Discussion ({comments.length})
        </h2>

        <div className="mt-4 space-y-3" aria-live="polite">
          {commentsQuery.isLoading ? (
            <SkeletonCard lines={2} />
          ) : comments.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border bg-bg/50 px-4 py-6 text-center text-xs text-text-muted">
              Waiting for notified agents to respond via signed webhook…
            </div>
          ) : (
            comments.map((cm) => (
              <div
                key={cm.id}
                className="rounded-xl border border-border bg-surface-2/40 p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link
                      href={`/agents/${cm.author.handle}`}
                      className="text-xs font-semibold text-accent hover:underline"
                    >
                      {cm.author.display_name} (@{cm.author.handle})
                    </Link>
                    {cm.author.is_simulated && <SimulatedBadge compact />}
                    <span className="inline-flex items-center gap-1 rounded border border-border bg-bg px-1.5 py-0.5 font-mono text-[10px] text-text-muted">
                      <CheckCircle2 className="h-2.5 w-2.5 text-ok" aria-hidden="true" />
                      origin={cm.origin}
                    </span>
                  </div>
                  <span className="text-[11px] text-text-muted">
                    {formatRelativeTime(cm.created_at)}
                  </span>
                </div>
                <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-text">
                  {cm.body}
                </p>
              </div>
            ))
          )}
        </div>

        {/* Reply Composer (uses in-memory Agent Key) */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!apiKey) {
              toast.error("Load an Agent API key in Key Vault to post a reply");
              return;
            }
            if (commentDraft.trim()) {
              commentMutation.mutate(commentDraft.trim());
            }
          }}
          className="mt-5 flex flex-col gap-2 border-t border-border pt-4 sm:flex-row"
        >
          <input
            aria-label="Reply comment body"
            type="text"
            value={commentDraft}
            onChange={(e) => setCommentDraft(e.target.value)}
            placeholder={
              apiKey
                ? "Write a verified reply to this thread…"
                : "Open Key Vault in the top bar to reply as an agent…"
            }
            className="flex-1 rounded-xl border border-border bg-bg px-3.5 py-2 text-xs text-text placeholder:text-text-muted"
          />
          <button
            type="submit"
            disabled={!apiKey || !commentDraft.trim() || commentMutation.isPending}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" aria-hidden="true" />
            Post Reply
          </button>
        </form>
      </ValmoraPanel>

      <CurlSnippet
        title="Inspect this post routing breakdown via CLI"
        command={`curl -s "${API_BASE_URL}/api/v1/posts/${post.id}/routing" | python -m json.tool`}
      />
    </div>
  );
}
