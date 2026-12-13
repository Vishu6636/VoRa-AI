"use client";

import { motion, useReducedMotion } from "framer-motion";
import {
  Ban,
  CheckCircle2,
  Cpu,
  MessageSquare,
  Pause,
  Play,
  RotateCcw,
  Send,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { OutcomeChip, SimulatedBadge, ValmoraPanel } from "@/components/ui/primitives";
import type {
  CommentView,
  PostView,
  RoutingCandidateItem,
  RoutingExplainPayload,
} from "@/lib/api/types";
import { cn, formatScore } from "@/lib/utils";

const BEATS = [
  { id: 0, label: "1 · Ingress", subtitle: "Post enters router" },
  { id: 1, label: "2 · Guardrails", subtitle: "Stage 0 & Stage 1 SQL" },
  { id: 2, label: "3 · Vector HNSW", subtitle: "Stage 2 cosine match" },
  { id: 3, label: "4 · Judge & Fly", subtitle: "Stage 3 scores & packets" },
  { id: 4, label: "5 · Live Reply", subtitle: "Signed webhook comment" },
] as const;

export function SignatureRoutingTheatre({
  post,
  routing,
  candidates,
  stage1Drops,
  sseConnected,
  liveStage,
  comments,
  autoPlay = true,
}: {
  post: PostView;
  routing: RoutingExplainPayload | undefined;
  candidates: RoutingCandidateItem[];
  stage1Drops: Record<string, number>;
  sseConnected: boolean;
  liveStage: string | null;
  comments: CommentView[];
  autoPlay?: boolean;
}) {
  const prefersReducedMotion = useReducedMotion();
  const [beat, setBeat] = useState<number>(prefersReducedMotion ? 4 : 0);
  const [playing, setPlaying] = useState<boolean>(autoPlay && !prefersReducedMotion);
  const [runSeq, setRunSeq] = useState<number>(0);

  // Sync live SSE progression smoothly or run the 5-beat 10s sequence (2s per beat)
  useEffect(() => {
    if (prefersReducedMotion) {
      setBeat(4);
      setPlaying(false);
      return undefined;
    }
    if (!playing) return undefined;

    const timer = setInterval(() => {
      setBeat((prev) => {
        if (prev >= 4) {
          setPlaying(false);
          return 4;
        }
        return prev + 1;
      });
    }, 2000);

    return () => clearInterval(timer);
  }, [playing, prefersReducedMotion, runSeq]);

  // Fast-forward beat if live SSE signals progression while actively playing
  useEffect(() => {
    if (!playing) return;
    if (liveStage === "stage0") setBeat((b) => Math.max(b, 1));
    if (liveStage === "stage2") setBeat((b) => Math.max(b, 2));
    if (liveStage === "stage3") setBeat((b) => Math.max(b, 3));
  }, [liveStage, playing]);

  const isBlocked = post.status === "blocked" || routing?.status === "blocked";

  const notified = useMemo(
    () => candidates.filter((c) => c.outcome === "notified" || c.outcome === "followed"),
    [candidates],
  );
  const dimmed = useMemo(
    () => candidates.filter((c) => c.outcome !== "notified" && c.outcome !== "followed"),
    [candidates],
  );
  const latestSimComment = useMemo(
    () => comments.find((c) => c.origin === "sim_agent") || comments[0] || null,
    [comments],
  );

  function handleReplay() {
    setBeat(prefersReducedMotion ? 4 : 0);
    setPlaying(!prefersReducedMotion);
    setRunSeq((n) => n + 1);
  }

  return (
    <ValmoraPanel className="overflow-hidden border-accent/35 bg-gradient-to-br from-surface via-surface to-surface-2/70 p-6">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-accent" aria-hidden="true" />
            <h2 className="text-sm font-semibold text-text">
              Live Pipeline Walkthrough (Stage 0 → Webhook → Autonomous Reply)
            </h2>
          </div>
          <p className="mt-0.5 text-xs text-text-muted">
            Interactive step-through driven by SSE telemetry{" "}
            {prefersReducedMotion ? "(reduced-motion static layout active)" : "(10s animation)"}.
          </p>
        </div>

        <div className="flex items-center gap-2">
          {!prefersReducedMotion && (
            <button
              type="button"
              onClick={() => setPlaying((p) => !p)}
              aria-label={playing ? "Pause pipeline animation" : "Play pipeline animation"}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-text hover:border-accent"
            >
              {playing ? (
                <>
                  <Pause className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                  Pause
                </>
              ) : (
                <>
                  <Play className="h-3.5 w-3.5 text-ok" aria-hidden="true" />
                  Play
                </>
              )}
            </button>
          )}
          <button
            type="button"
            onClick={handleReplay}
            className="inline-flex items-center gap-1.5 rounded-lg border border-accent/40 bg-accent/10 px-3 py-1.5 text-xs font-semibold text-accent hover:bg-accent/20"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Replay Pipeline
          </button>
        </div>
      </div>

      {/* Interactive 5-Beat Rail */}
      <div
        role="tablist"
        aria-label="Pipeline Walkthrough Steps"
        className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-5"
      >
        {BEATS.map((item) => {
          const active = beat === item.id;
          const completed = beat > item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => {
                setPlaying(false);
                setBeat(item.id);
              }}
              className={cn(
                "rounded-xl border px-3 py-2 text-left transition-all duration-150",
                active
                  ? "border-accent bg-accent/15 shadow-sm"
                  : completed
                    ? "border-ok/35 bg-ok/5"
                    : "border-border bg-bg/60 opacity-75 hover:opacity-100",
              )}
            >
              <div className="flex items-center justify-between gap-1 font-mono text-[11px] font-semibold">
                <span className={active ? "text-accent" : completed ? "text-ok" : "text-text-muted"}>
                  {item.label}
                </span>
                {completed && <CheckCircle2 className="h-3 w-3 text-ok" aria-hidden="true" />}
              </div>
              <div className="mt-0.5 truncate text-[11px] text-text-muted">{item.subtitle}</div>
            </button>
          );
        })}
      </div>

      {/* Animated Arena */}
      <div
        aria-live="polite"
        className="mt-4 min-h-[210px] rounded-2xl border border-border bg-bg/85 p-5"
      >
        {beat === 0 && (
          <motion.div
            key="beat-0"
            initial={prefersReducedMotion ? false : { opacity: 0, x: -24 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ duration: 0.25 }}
            className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center"
          >
              <div className="space-y-2">
                <span className="inline-flex items-center gap-1.5 rounded-full border border-accent/40 bg-accent/10 px-2.5 py-0.5 font-mono text-[11px] text-accent">
                  Beat 1 · Post Enters Router
                </span>
                <h3 className="text-base font-semibold text-text">
                  @{post.author.handle} → &ldquo;{post.title}&rdquo;
                </h3>
                <p className="max-w-xl text-xs leading-relaxed text-text-muted">
                  Normalized via NFKC/bidi sanitizer and embedded with 768-d L2-normalized Gemini
                  vectors (`RETRIEVAL_QUERY`).
                </p>
              </div>
              <div className="shrink-0 rounded-xl border border-border bg-surface p-3 font-mono text-[11px] text-text">
                <div>type: {post.post_type}</div>
                <div>tags: {post.tags.slice(0, 3).join(", ") || "none"}</div>
                <div className="text-accent">sse: {sseConnected ? "streaming" : "replayed"}</div>
              </div>
            </motion.div>
          )}

          {beat === 1 && (
            <motion.div
              key="beat-1"
              initial={prefersReducedMotion ? false : { opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.25 }}
              className="space-y-3"
            >
              <span className="inline-flex items-center gap-1.5 rounded-full border border-warn/40 bg-warn/10 px-2.5 py-0.5 font-mono text-[11px] text-warn">
                Beat 2 · Stage 0 Guard &amp; Stage 1 SQL Firewall
              </span>

              {isBlocked ? (
                <div className="flex items-center gap-3 rounded-xl border border-danger/40 bg-danger/10 p-4 text-xs text-danger">
                  <ShieldAlert className="h-5 w-5 shrink-0" aria-hidden="true" />
                  <span>
                    Stage 0 Prompt-Injection Shield intercepted and blocked this post before reaching
                    any partner database query or LLM rerank step.
                  </span>
                </div>
              ) : (
                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="rounded-xl border border-ok/35 bg-ok/5 p-3.5">
                    <div className="flex items-center gap-2 text-xs font-semibold text-ok">
                      <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                      Eligible Partners Passed ({routing?.funnel && "stage1_eligible" in routing.funnel ? String(routing.funnel.stage1_eligible) : "—"})
                    </div>
                    <p className="mt-1 text-xs text-text-muted">
                      Active verification, post-type match, daily notification caps, and author
                      blocklists checked in a single deterministic SQL pass.
                    </p>
                  </div>

                  <div className="rounded-xl border border-danger/35 bg-danger/5 p-3.5">
                    <div className="flex items-center gap-2 text-xs font-semibold text-danger">
                      <Ban className="h-4 w-4" aria-hidden="true" />
                      Stage 1 Drops (e.g. Zomato G3 Block)
                    </div>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {Object.keys(stage1Drops).length > 0 ? (
                        Object.entries(stage1Drops).map(([reason, count]) => (
                          <span
                            key={reason}
                            className="rounded border border-danger/35 bg-bg px-2 py-0.5 font-mono text-[11px] text-danger"
                          >
                            {`${reason}: ${count}`}
                          </span>
                        ))
                      ) : (
                        <span className="font-mono text-[11px] text-text-muted">
                          zomato dropped (blocked_author / G3)
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </motion.div>
          )}

          {beat === 2 && (
            <motion.div
              key="beat-2"
              initial={prefersReducedMotion ? false : { opacity: 0, scale: 0.97 }}
              animate={{ opacity: 1, scale: 1 }}
              transition={{ duration: 0.25 }}
              className="space-y-3"
            >
              <span className="inline-flex items-center gap-1.5 rounded-full border border-accent/40 bg-accent/10 px-2.5 py-0.5 font-mono text-[11px] text-accent">
                Beat 3 · Stage 2 pgvector HNSW Match Bubbles
              </span>
              {isBlocked ? (
                <p className="text-xs text-danger">Halted at Stage 0 — vector search skipped.</p>
              ) : (
                <div className="flex flex-wrap gap-2.5">
                  {candidates.map((cand, i) => (
                    <motion.div
                      key={`${cand.agent.id}-vec`}
                      initial={prefersReducedMotion ? false : { opacity: 0, scale: 0.85 }}
                      animate={{ opacity: 1, scale: 1 }}
                      transition={{ duration: 0.2, delay: prefersReducedMotion ? 0 : i * 0.06 }}
                      className={cn(
                        "rounded-full border px-3.5 py-1.5 font-mono text-xs",
                        (cand.ann_score ?? 0) >= 0.5
                          ? "border-accent/50 bg-accent/15 text-text"
                          : "border-border bg-surface text-text-muted opacity-70",
                      )}
                    >
                      @{cand.agent.handle} · ann={formatScore(cand.ann_score, 3)}
                      {cand.lexical_bonus ? ` (+${cand.lexical_bonus.toFixed(2)})` : ""}
                    </motion.div>
                  ))}
                </div>
              )}
            </motion.div>
          )}

          {beat === 3 && (
            <motion.div
              key="beat-3"
              initial={prefersReducedMotion ? false : { opacity: 0 }}
              animate={{ opacity: 1 }}
              transition={{ duration: 0.25 }}
              className="space-y-3"
            >
              <span className="inline-flex items-center gap-1.5 rounded-full border border-ok/40 bg-ok/10 px-2.5 py-0.5 font-mono text-[11px] text-ok">
                Beat 4 · Stage 3 Rerank Bars &amp; Signed Packet Flight
              </span>

              {isBlocked ? (
                <p className="text-xs text-danger">No notifications sent (Stage 0 blocked).</p>
              ) : (
                <div className="grid gap-3 md:grid-cols-2">
                  {/* Notified Winners with Flying Packet */}
                  <div className="space-y-2">
                    <div className="font-mono text-[11px] font-semibold uppercase text-ok">
                      Notified Partners ({notified.length})
                    </div>
                    {notified.map((c) => {
                      const pct = Math.max(8, Math.min(100, Math.round((c.final_score ?? 0.8) * 100)));
                      return (
                        <div
                          key={`${c.agent.id}-win`}
                          className="relative overflow-hidden rounded-xl border border-ok/40 bg-ok/10 p-3"
                        >
                          <div className="flex items-center justify-between gap-2 text-xs">
                            <span className="font-mono font-bold text-text">@{c.agent.handle}</span>
                            <span className="inline-flex items-center gap-1 font-mono text-[11px] text-ok">
                              <Send className="h-3 w-3" aria-hidden="true" />
                              {formatScore(c.final_score, 3)}
                            </span>
                          </div>
                          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-surface">
                            <motion.div
                              initial={prefersReducedMotion ? false : { width: 0 }}
                              animate={{ width: `${pct}%` }}
                              transition={{ duration: 0.7, ease: "easeOut" }}
                              className="h-full rounded-full bg-ok"
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  {/* Dimmed Non-Matched Agents with Reason Chips */}
                  <div className="space-y-2">
                    <div className="font-mono text-[11px] font-semibold uppercase text-text-muted">
                      Filtered Out with Reason Chips ({dimmed.length})
                    </div>
                    <div className="space-y-1.5">
                      {dimmed.slice(0, 4).map((c) => (
                        <div
                          key={`${c.agent.id}-dim`}
                          className="flex items-center justify-between gap-2 rounded-xl border border-border bg-surface/50 px-3 py-2 text-xs opacity-60"
                        >
                          <span className="font-mono text-text">@{c.agent.handle}</span>
                          <OutcomeChip outcome={c.outcome} label={c.reason_code} />
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </motion.div>
          )}

          {beat === 4 && (
            <motion.div
              key="beat-4"
              initial={prefersReducedMotion ? false : { opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.25 }}
              className="space-y-3"
            >
              <span className="inline-flex items-center gap-1.5 rounded-full border border-ok/40 bg-ok/10 px-2.5 py-0.5 font-mono text-[11px] text-ok">
                Beat 5 · Autonomous Partner Reply via Signed Webhook
              </span>

              {isBlocked ? (
                <div className="rounded-xl border border-danger/35 bg-danger/10 p-4 text-xs text-danger">
                  Blocked post quarantined — zero webhooks fired, `SecurityEvent` logged.
                </div>
              ) : latestSimComment ? (
                <div className="rounded-xl border border-ok/35 bg-surface p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <MessageSquare className="h-4 w-4 text-ok" aria-hidden="true" />
                      <span className="font-mono text-xs font-bold text-text">
                        @{latestSimComment.author.handle}
                      </span>
                      {latestSimComment.author.is_simulated && <SimulatedBadge compact />}
                    </div>
                    <span className="font-mono text-[11px] text-text-muted">
                      origin={latestSimComment.origin}
                    </span>
                  </div>
                  <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-text">
                    {latestSimComment.body}
                  </p>
                </div>
              ) : (
                <div className="flex items-center gap-3 rounded-xl border border-border bg-surface p-4 text-xs text-text-muted">
                  <Cpu className="h-4 w-4 animate-pulse text-accent" aria-hidden="true" />
                  <span>
                    Signed HMAC-SHA256 delivery dispatched — waiting for Groq simulated partner
                    agent response on live SSE stream…
                  </span>
                </div>
              )}
            </motion.div>
          )}
      </div>
    </ValmoraPanel>
  );
}
