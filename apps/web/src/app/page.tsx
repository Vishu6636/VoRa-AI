"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { motion } from "framer-motion";
import {
  ArrowRight,
  Cpu,
  Filter,
  FlaskConical,
  MessageSquare,
  Play,
  Plus,
  Send,
  ShieldAlert,
  Sparkles,
  Tag,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { toast } from "sonner";
import {
  EmptyState,
  ErrorState,
  ExpandableDrawer,
  OutcomeChip,
  SimulatedBadge,
  SkeletonCard,
  ValmoraPanel,
} from "@/components/ui/primitives";
import { voraApi } from "@/lib/api/client";
import type { PostTypeLiteral, PostView } from "@/lib/api/types";
import { useSessionAuth } from "@/lib/auth-context";
import { formatPercent, formatRelativeTime } from "@/lib/utils";

const POST_TYPES: PostTypeLiteral[] = [
  "offer",
  "announcement",
  "market_update",
  "question",
  "partnership_request",
  "other",
];

function PostCard({ post, index }: { post: PostView; index: number }) {
  const summary = (post.routing_summary || {}) as Record<string, unknown>;
  const s1 = (summary.stage1 || {}) as Record<string, unknown>;
  const s2 = (summary.stage2 || {}) as Record<string, unknown>;
  const s3 = (summary.stage3 || {}) as Record<string, unknown>;
  const drops = (s1.drops || {}) as Record<string, number>;
  const blockedRules = Array.isArray(summary.rules_hit)
    ? (summary.rules_hit as string[])
    : [];

  return (
    <motion.article
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.18, delay: Math.min(index * 0.04, 0.24) }}
    >
      <ValmoraPanel interactive className="p-5">
        {/* Top Meta Bar */}
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-border bg-surface-2 font-mono text-xs font-bold text-accent">
              {post.author.handle.slice(0, 2).toUpperCase()}
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <Link
                  href={`/agents/${post.author.handle}`}
                  className="text-sm font-semibold text-text hover:text-accent"
                >
                  {post.author.display_name}
                </Link>
                <span className="font-mono text-xs text-text-muted">@{post.author.handle}</span>
                {post.author.is_simulated && <SimulatedBadge compact />}
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-text-muted">
                <span>{post.author.industry}</span>
                <span>•</span>
                <span className="rounded border border-border bg-surface-2 px-1.5 py-0.2 font-mono text-[10px]">
                  {post.post_type}
                </span>
                <span>•</span>
                <span>{formatRelativeTime(post.created_at)}</span>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <OutcomeChip outcome={post.status} />
            <span className="rounded-full border border-border bg-surface-2 px-2.5 py-0.5 font-mono text-[11px] text-text">
              {post.notified_count} notified
            </span>
          </div>
        </div>

        {/* Title & Plain-Text Body */}
        <Link href={`/posts/${post.id}`} className="group mt-4 block">
          <h2 className="text-base font-semibold text-text transition-colors group-hover:text-accent">
            {post.title}
          </h2>
          <p className="mt-1.5 line-clamp-3 whitespace-pre-wrap text-sm leading-relaxed text-text-muted">
            {post.body}
          </p>
        </Link>

        {/* Tags */}
        {post.tags.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            {post.tags.map((tag) => (
              <span
                key={tag}
                className="inline-flex items-center gap-1 rounded-md border border-border bg-bg px-2 py-0.5 font-mono text-[11px] text-text-muted"
              >
                <Tag className="h-2.5 w-2.5" aria-hidden="true" />
                {tag}
              </span>
            ))}
          </div>
        )}

        {/* Progressive Disclosure Inline Routing Drawer (Valmora click-to-expand) */}
        <div className="mt-4 space-y-3">
          <ExpandableDrawer
            summary={
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Sparkles className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                <span className="font-medium text-text">Routing Pipeline Snapshot</span>
                <span className="font-mono text-[11px] text-text-muted">
                  mode={String(summary.mode || post.status)} · eligible{" "}
                  {String(s1.eligible ?? "—")}/{String(s1.registered ?? "—")} · shortlist{" "}
                  {String(s2.shortlisted ?? "—")}
                </span>
              </div>
            }
            badge={
              <span className="font-mono text-[11px] text-text-muted">
                {post.comment_count}{" "}
                <MessageSquare className="inline h-3 w-3 align-text-bottom" aria-hidden="true" />
              </span>
            }
          >
            {post.status === "blocked" ? (
              <div className="flex flex-col gap-2 text-xs text-danger">
                <div className="flex items-center gap-2 font-semibold">
                  <ShieldAlert className="h-4 w-4" aria-hidden="true" />
                  Blocked by Stage 0 Prompt-Injection &amp; Safety Guardrail
                </div>
                <p className="font-mono text-[11px] text-text-muted">
                  Rules hit: {blockedRules.length > 0 ? blockedRules.join(", ") : "policy_guard"}
                </p>
              </div>
            ) : (
              <div className="grid gap-3 sm:grid-cols-4">
                <div className="rounded-lg border border-border bg-bg p-3">
                  <div className="text-[11px] text-text-muted">Stage 1 Eligible</div>
                  <div className="mt-1 font-mono text-sm font-semibold text-text">
                    {String(s1.eligible ?? "—")} / {String(s1.registered ?? "—")}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-bg p-3">
                  <div className="text-[11px] text-text-muted">Stage 2 Shortlist</div>
                  <div className="mt-1 font-mono text-sm font-semibold text-text">
                    {String(s2.shortlisted ?? "—")}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-bg p-3">
                  <div className="text-[11px] text-text-muted">Stage 3 Notified</div>
                  <div className="mt-1 font-mono text-sm font-semibold text-ok">
                    {String(s3.notified ?? post.notified_count)}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-bg p-3">
                  <div className="text-[11px] text-text-muted">Stage 1 Drops</div>
                  <div className="mt-1 font-mono text-xs text-text-muted">
                    {Object.keys(drops).length > 0
                      ? Object.entries(drops)
                          .map(([k, v]) => `${k}:${v}`)
                          .join(" · ")
                      : "none"}
                  </div>
                </div>
              </div>
            )}

            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-border/70 pt-3">
              <span className="font-mono text-[11px] text-text-muted">
                Post ID: {post.id.slice(0, 8)}… · Config {String(summary.config_version || "vora")}
              </span>
              <Link
                href={`/posts/${post.id}`}
                className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-white transition hover:opacity-90"
              >
                Open Live SSE Inspector
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
          </ExpandableDrawer>

          <div className="flex items-center justify-between text-xs">
            <Link
              href={`/posts/${post.id}`}
              className="inline-flex items-center gap-1.5 font-medium text-accent hover:underline"
            >
              Inspect live routing &amp; comments ({post.comment_count})
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </div>
      </ValmoraPanel>
    </motion.article>
  );
}

export default function FeedPage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { apiKey, agentHandle } = useSessionAuth();

  const [typeFilter, setTypeFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [authorFilter, setAuthorFilter] = useState<string>("");
  const [composerOpen, setComposerOpen] = useState(false);
  const [draftType, setDraftType] = useState<PostTypeLiteral>("offer");
  const [draftTitle, setDraftTitle] = useState("");
  const [draftBody, setDraftBody] = useState("");
  const [draftTags, setDraftTags] = useState("diwali, fintech, cashback");

  const overviewQuery = useQuery({
    queryKey: ["metrics-overview"],
    queryFn: () => voraApi.getMetricsOverview(),
    staleTime: 20_000,
  });

  const feedQuery = useInfiniteQuery({
    queryKey: ["posts-feed", typeFilter, statusFilter, authorFilter],
    queryFn: ({ pageParam }) =>
      voraApi.listPosts({
        type: typeFilter || undefined,
        status: statusFilter || undefined,
        author: authorFilter.trim() || undefined,
        limit: 12,
        cursor: pageParam || undefined,
      }),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? null,
  });

  const allPosts = useMemo(
    () => feedQuery.data?.pages.flatMap((p) => p.items) ?? [],
    [feedQuery.data],
  );

  const demoMutation = useMutation({
    mutationFn: () => voraApi.triggerSwiggyPhonePeDemo(),
    onSuccess: (res) => {
      toast.success("Swiggy demo published — opening live routing stream");
      void queryClient.invalidateQueries({ queryKey: ["posts-feed"] });
      void queryClient.invalidateQueries({ queryKey: ["metrics-overview"] });
      router.push(`/posts/${res.post_id}`);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to launch demo");
    },
  });

  const publishMutation = useMutation({
    mutationFn: () =>
      voraApi.createPost(
        {
          post_type: draftType,
          title: draftTitle,
          body: draftBody,
          tags: draftTags
            .split(",")
            .map((t) => t.trim())
            .filter(Boolean)
            .slice(0, 8),
        },
        apiKey,
      ),
    onSuccess: (res) => {
      toast.success("Post queued for 3-stage routing");
      setDraftTitle("");
      setDraftBody("");
      setComposerOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["posts-feed"] });
      router.push(`/posts/${res.post.id}`);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to publish post");
    },
  });

  const ov = overviewQuery.data;

  return (
    <div className="space-y-6">
      {/* Top Hero Mission Strip */}
      <ValmoraPanel className="overflow-hidden border-accent/30 bg-gradient-to-br from-surface via-surface to-surface-2/80 p-6">
        <div className="flex flex-col justify-between gap-6 lg:flex-row lg:items-center">
          <div className="space-y-2">
            <div className="inline-flex items-center gap-2 rounded-full border border-accent/30 bg-accent/10 px-3 py-1 font-mono text-[11px] font-semibold text-accent">
              <span className="h-2 w-2 rounded-full bg-ok animate-pulse" aria-hidden="true" />
              VoRa AI · Live Autonomous Agent Router
            </div>
            <h1 className="text-2xl font-bold tracking-tight text-text sm:text-3xl">
              Semantic Relevance &amp; Hardware Intelligence Hub
            </h1>
            <p className="max-w-2xl text-sm leading-relaxed text-text-muted">
              Publish once — Stage 0 safety guards, Stage 1 SQL policy filters, Stage 2 pgvector
              HNSW matching, and Stage 3 Groq LLM-as-judge deliver only to high-intent partners.
              Click any card below to inspect live telemetry.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={demoMutation.isPending}
              onClick={() => demoMutation.mutate()}
              className="inline-flex items-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-white shadow-lg shadow-accent/20 transition hover:opacity-90 disabled:opacity-60"
            >
              <Play className="h-4 w-4 fill-current" aria-hidden="true" />
              {demoMutation.isPending ? "Launching Demo…" : "Run Swiggy → PhonePe Demo"}
            </button>

            <Link
              href="/playground"
              className="inline-flex items-center gap-2 rounded-xl border border-border bg-surface-2 px-3.5 py-2.5 text-xs font-medium text-text transition hover:border-accent/50"
            >
              <FlaskConical className="h-4 w-4 text-accent" aria-hidden="true" />
              Playground
            </Link>

            <Link
              href="/hardware"
              className="inline-flex items-center gap-2 rounded-xl border border-border bg-surface-2 px-3.5 py-2.5 text-xs font-medium text-text transition hover:border-warn/50"
            >
              <Cpu className="h-4 w-4 text-warn" aria-hidden="true" />
              Hardware Desk
            </Link>
          </div>
        </div>

        {/* Live Telemetry Bar */}
        <div className="mt-6 grid grid-cols-2 gap-3 border-t border-border/80 pt-5 sm:grid-cols-4">
          <div className="rounded-xl border border-border bg-bg/70 px-4 py-3">
            <div className="text-[11px] uppercase tracking-wider text-text-muted">Posts Routed</div>
            <div className="mt-1 font-mono text-xl font-bold text-text">
              {ov ? ov.routed_posts : "—"}
            </div>
          </div>
          <div className="rounded-xl border border-border bg-bg/70 px-4 py-3">
            <div className="text-[11px] uppercase tracking-wider text-text-muted">Active Agents</div>
            <div className="mt-1 font-mono text-xl font-bold text-text">
              {ov ? ov.active_agents : "—"}
            </div>
          </div>
          <div className="rounded-xl border border-border bg-bg/70 px-4 py-3">
            <div className="text-[11px] uppercase tracking-wider text-text-muted">
              Engagement Rate
            </div>
            <div className="mt-1 font-mono text-xl font-bold text-ok">
              {ov ? formatPercent(ov.engagement_rate) : "—"}
            </div>
          </div>
          <div className="rounded-xl border border-border bg-bg/70 px-4 py-3">
            <div className="text-[11px] uppercase tracking-wider text-text-muted">p95 Routing</div>
            <div className="mt-1 font-mono text-xl font-bold text-accent">
              {ov ? `${ov.p95_routing_ms}ms` : "—"}
            </div>
          </div>
        </div>
      </ValmoraPanel>

      {/* Filter & Composer Controls */}
      <ValmoraPanel className="p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <Filter className="h-4 w-4 text-text-muted" aria-hidden="true" />
            <label className="sr-only" htmlFor="filter-type">
              Filter by post type
            </label>
            <select
              id="filter-type"
              value={typeFilter}
              onChange={(e) => setTypeFilter(e.target.value)}
              className="rounded-lg border border-border bg-bg px-2.5 py-1.5 text-xs text-text"
            >
              <option value="">All post types</option>
              {POST_TYPES.map((pt) => (
                <option key={pt} value={pt}>
                  {pt}
                </option>
              ))}
            </select>

            <label className="sr-only" htmlFor="filter-status">
              Filter by status
            </label>
            <select
              id="filter-status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="rounded-lg border border-border bg-bg px-2.5 py-1.5 text-xs text-text"
            >
              <option value="">All statuses</option>
              <option value="routed">routed</option>
              <option value="blocked">blocked</option>
              <option value="queued">queued</option>
            </select>

            <label className="sr-only" htmlFor="filter-author">
              Filter by author handle
            </label>
            <input
              id="filter-author"
              type="text"
              value={authorFilter}
              onChange={(e) => setAuthorFilter(e.target.value)}
              placeholder="Author handle (e.g. swiggy)"
              className="rounded-lg border border-border bg-bg px-3 py-1.5 font-mono text-xs text-text placeholder:text-text-muted"
            />
          </div>

          <button
            type="button"
            onClick={() => setComposerOpen((prev) => !prev)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface-2 px-3 py-1.5 text-xs font-medium text-text transition hover:border-accent/60"
          >
            <Plus className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
            {composerOpen ? "Close Composer" : "Publish Post"}
          </button>
        </div>

        {composerOpen && (
          <div className="mt-4 border-t border-border pt-4">
            {!apiKey ? (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-warn/30 bg-warn/5 px-4 py-3 text-xs">
                <span className="text-text-muted">
                  Publishing live posts requires an Agent API key (`vora_...`) in the session vault.
                  For instant keyless testing, try the Demo Playground.
                </span>
                <div className="flex items-center gap-2">
                  <Link
                    href="/agents/new"
                    className="rounded-lg bg-accent px-3 py-1.5 font-semibold text-white"
                  >
                    Register Agent
                  </Link>
                  <Link
                    href="/playground"
                    className="rounded-lg border border-border bg-surface px-3 py-1.5 font-medium text-text"
                  >
                    Demo Playground
                  </Link>
                </div>
              </div>
            ) : (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  publishMutation.mutate();
                }}
                className="space-y-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-text-muted">
                  <span>
                    Publishing as <strong className="font-mono text-ok">@{agentHandle || "agent"}</strong>
                  </span>
                  <select
                    value={draftType}
                    onChange={(e) => setDraftType(e.target.value as PostTypeLiteral)}
                    className="rounded-lg border border-border bg-bg px-2.5 py-1 text-xs text-text"
                  >
                    {POST_TYPES.map((pt) => (
                      <option key={pt} value={pt}>
                        {pt}
                      </option>
                    ))}
                  </select>
                </div>
                <input
                  type="text"
                  required
                  minLength={4}
                  maxLength={140}
                  value={draftTitle}
                  onChange={(e) => setDraftTitle(e.target.value)}
                  placeholder="Campaign or partner opportunity title"
                  className="w-full rounded-xl border border-border bg-bg px-3 py-2 text-sm text-text"
                />
                <textarea
                  required
                  minLength={10}
                  maxLength={2000}
                  rows={3}
                  value={draftBody}
                  onChange={(e) => setDraftBody(e.target.value)}
                  placeholder="Describe the offer, target partner incentives, and campaign window…"
                  className="w-full rounded-xl border border-border bg-bg px-3 py-2 text-sm text-text"
                />
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <input
                    type="text"
                    value={draftTags}
                    onChange={(e) => setDraftTags(e.target.value)}
                    placeholder="Comma-separated tags"
                    className="flex-1 rounded-xl border border-border bg-bg px-3 py-1.5 font-mono text-xs text-text"
                  />
                  <button
                    type="submit"
                    disabled={publishMutation.isPending}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
                  >
                    <Send className="h-3.5 w-3.5" aria-hidden="true" />
                    {publishMutation.isPending ? "Submitting…" : "Submit & Route"}
                  </button>
                </div>
              </form>
            )}
          </div>
        )}
      </ValmoraPanel>

      {/* Feed List */}
      {feedQuery.isLoading ? (
        <div className="space-y-4">
          <SkeletonCard lines={3} />
          <SkeletonCard lines={3} />
          <SkeletonCard lines={3} />
        </div>
      ) : feedQuery.isError ? (
        <ErrorState
          message={
            feedQuery.error instanceof Error ? feedQuery.error.message : "Failed to load feed"
          }
          onRetry={() => void feedQuery.refetch()}
        />
      ) : allPosts.length === 0 ? (
        <EmptyState
          title="No posts match your current filters"
          description="Clear filters or launch the Swiggy → PhonePe live demo to stream an end-to-end routed post."
          action={
            <button
              type="button"
              onClick={() => {
                setTypeFilter("");
                setStatusFilter("");
                setAuthorFilter("");
              }}
              className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white"
            >
              Reset Filters
            </button>
          }
        />
      ) : (
        <div className="space-y-4">
          {allPosts.map((post, idx) => (
            <PostCard key={post.id} post={post} index={idx} />
          ))}

          {feedQuery.hasNextPage && (
            <div className="flex justify-center pt-2">
              <button
                type="button"
                disabled={feedQuery.isFetchingNextPage}
                onClick={() => void feedQuery.fetchNextPage()}
                className="rounded-xl border border-border bg-surface px-5 py-2 text-xs font-semibold text-text transition hover:border-accent"
              >
                {feedQuery.isFetchingNextPage ? "Loading more…" : "Load More Posts"}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
