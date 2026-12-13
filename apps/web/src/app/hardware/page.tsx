"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  HardDrive,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Terminal,
  Wrench,
} from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import {
  CurlSnippet,
  ErrorState,
  ExpandableDrawer,
  OutcomeChip,
  SimulatedBadge,
  SkeletonCard,
  ValmoraPanel,
} from "@/components/ui/primitives";
import { API_BASE_URL, voraApi } from "@/lib/api/client";
import type { HwToolTraceEntry } from "@/lib/api/types";
import { cn } from "@/lib/utils";

interface LocalChatTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  grounded?: boolean | null;
  ungroundedClaims?: string[];
  toolTrace?: HwToolTraceEntry[];
  simulated?: boolean;
  provider?: string;
}

const SUGGESTED_QUESTIONS = [
  "Can I add more RAM, and how much?",
  "and what about the GPU?",
  "Is my SSD NVMe?",
  "How many CPU cores and threads do I have?",
  "How is my battery health?",
  "Can I add more RAM, and how many slots are free?",
];

function renderSafeInlineText(content: string) {
  const tokens = content.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return tokens.map((tok, idx) => {
    if (tok.startsWith("**") && tok.endsWith("**") && tok.length > 4) {
      return (
        <strong key={idx} className="font-semibold text-text">
          {tok.slice(2, -2)}
        </strong>
      );
    }
    if (tok.startsWith("`") && tok.endsWith("`") && tok.length > 2) {
      return (
        <code
          key={idx}
          className="rounded border border-border bg-bg px-1 py-0.5 font-mono text-[0.85em] text-accent"
        >
          {tok.slice(1, -1)}
        </code>
      );
    }
    return tok;
  });
}

export default function HardwareDeskPage() {
  const [profile, setProfile] = useState("thinkpad-nvme");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [turns, setTurns] = useState<LocalChatTurn[]>([]);
  const [input, setInput] = useState("");

  const capsQuery = useQuery({
    queryKey: ["hw-caps", profile],
    queryFn: () => voraApi.getHwCapabilities({ mode: "fixture", profile }),
  });

  const toolsQuery = useQuery({
    queryKey: ["hw-tools", profile],
    queryFn: () => voraApi.getHwTools({ mode: "fixture", profile }),
  });

  const createSessionMutation = useMutation({
    mutationFn: (targetProfile: string) =>
      voraApi.createHwSession({ mode: "fixture", profile: targetProfile }),
    onSuccess: (session) => {
      setSessionId(session.id);
      setTurns([]);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to initialize hardware session");
    },
  });

  useEffect(() => {
    createSessionMutation.mutate(profile);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [profile]);

  const askMutation = useMutation({
    mutationFn: async (question: string) => {
      let sid = sessionId;
      if (!sid) {
        const created = await voraApi.createHwSession({ mode: "fixture", profile });
        sid = created.id;
        setSessionId(sid);
      }
      return voraApi.askHwQuestion(sid, question);
    },
    onMutate: (question) => {
      setTurns((prev) => [
        ...prev,
        { id: `u-${Date.now()}`, role: "user", content: question },
      ]);
      setInput("");
    },
    onSuccess: (res) => {
      setTurns((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: "assistant",
          content: res.answer,
          grounded: res.grounded,
          ungroundedClaims: res.ungrounded_claims,
          toolTrace: res.tool_trace,
          simulated: res.simulated,
          provider: res.provider,
        },
      ]);
    },
    onError: (err) => {
      const msg = err instanceof Error ? err.message : "Hardware query failed";
      toast.error(msg);
      setTurns((prev) => [
        ...prev,
        {
          id: `e-${Date.now()}`,
          role: "assistant",
          content: `Request error: ${msg}`,
          grounded: false,
        },
      ]);
    },
  });

  const caps = capsQuery.data;
  const tools = toolsQuery.data ?? [];
  const profiles = caps?.available_profiles ?? ["thinkpad-nvme", "gaming-nvidia", "minimal-vm"];

  function sendQuestion(q: string) {
    const cleaned = q.trim();
    if (!cleaned || askMutation.isPending) return;
    askMutation.mutate(cleaned);
  }

  return (
    <div className="space-y-6">
      {/* Header + Simulated Banner */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold text-text">
            <Cpu className="h-6 w-6 text-warn" aria-hidden="true" />
            Read-Only Hardware Desk (Problem 2)
          </h1>
          <p className="mt-1 text-sm text-text-muted">
            Allow-listed Linux inspection engine shared with the `hwq` CLI — `shell=False`,
            privacy-redacted cloud payloads, and anti-hallucination verification.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="hw-profile" className="text-xs font-medium text-text-muted">
            Profile:
          </label>
          <select
            id="hw-profile"
            value={profile}
            onChange={(e) => setProfile(e.target.value)}
            className="rounded-xl border border-border bg-surface px-3 py-1.5 font-mono text-xs text-text"
          >
            {profiles.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>

          <button
            type="button"
            disabled={createSessionMutation.isPending}
            onClick={() => createSessionMutation.mutate(profile)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-surface px-3 py-1.5 text-xs font-medium text-text hover:border-accent"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Reset Session
          </button>
        </div>
      </div>

      {/* Explicit SIMULATED fixture banner (§13.7 / AC-M4-08) */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-warn/40 bg-warn/10 px-4 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <SimulatedBadge />
          <span className="font-medium text-text">
            Inspecting simulated Linux profile{" "}
            <strong className="font-mono text-warn">{profile}</strong> — browsers cannot read your
            local PC hardware directly (run CLI <span className="font-mono">hwq --mode live</span>{" "}
            for your own machine)
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-text-muted">
          <span>provider={caps?.provider || "groq"}</span>
          <span>·</span>
          <span>tools={caps?.tools_available.length ?? "—"}/13</span>
          {sessionId && (
            <>
              <span>·</span>
              <span>session={sessionId.slice(0, 8)}</span>
            </>
          )}
        </div>
      </div>

      {capsQuery.isError && (
        <ErrorState
          message={
            capsQuery.error instanceof Error
              ? capsQuery.error.message
              : "Failed to load hardware capabilities"
          }
          onRetry={() => void capsQuery.refetch()}
        />
      )}

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left/Center Conversational Console */}
        <div className="space-y-4 lg:col-span-8">
          <ValmoraPanel className="flex min-h-[460px] flex-col justify-between p-5">
            <div className="space-y-4" aria-live="polite">
              {/* Quick Chips */}
              <div className="space-y-2 border-b border-border pb-4">
                <div className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-text-muted">
                  <Sparkles className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                  12-Question Suite &amp; Follow-up Prompts
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {SUGGESTED_QUESTIONS.map((q) => (
                    <button
                      key={q}
                      type="button"
                      disabled={askMutation.isPending}
                      onClick={() => sendQuestion(q)}
                      className="rounded-lg border border-border bg-surface-2 px-2.5 py-1 text-left text-[11px] text-text transition hover:border-accent/60 hover:text-accent disabled:opacity-50"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </div>

              {/* Conversation History */}
              {turns.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-12 text-center">
                  <HardDrive className="h-8 w-8 text-accent/60" aria-hidden="true" />
                  <h2 className="mt-3 text-sm font-semibold text-text">
                    Ask About RAM Upgrades, NVMe, GPU VRAM, or Battery Health
                  </h2>
                  <p className="mt-1 max-w-md text-xs text-text-muted">
                    Switch to <span className="font-mono text-warn">minimal-vm</span> above to
                    observe honest <span className="font-mono">permission_denied</span> &ldquo;cannot
                    determine&rdquo; behavior without fabricated specs.
                  </p>
                </div>
              ) : (
                <div className="space-y-4">
                  {turns.map((turn) => {
                    const isCannotDetermine =
                      turn.role === "assistant" &&
                      /cannot determine/i.test(turn.content);
                    const hasPermDenied = Boolean(
                      turn.toolTrace?.some((t) => t.status === "permission_denied"),
                    );

                    return (
                      <div
                        key={turn.id}
                        className={cn(
                          "rounded-2xl border p-4",
                          turn.role === "user"
                            ? "ml-8 border-accent/35 bg-accent/10"
                            : isCannotDetermine || hasPermDenied
                              ? "mr-4 border-warn/40 bg-warn/5"
                              : "mr-4 border-border bg-surface-2/50",
                        )}
                      >
                        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                          <span className="font-mono text-[11px] font-semibold uppercase text-text-muted">
                            {turn.role === "user"
                              ? "You"
                              : `VoRa Hardware Desk (${turn.provider || "groq"})`}
                          </span>

                          {turn.role === "assistant" && (
                            <div className="flex items-center gap-2">
                              {turn.grounded === true ? (
                                <span className="inline-flex items-center gap-1 rounded-full border border-ok/30 bg-ok/10 px-2 py-0.5 font-mono text-[10px] text-ok">
                                  <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                                  grounded
                                </span>
                              ) : turn.grounded === false ? (
                                <span className="inline-flex items-center gap-1 rounded-full border border-danger/30 bg-danger/10 px-2 py-0.5 font-mono text-[10px] text-danger">
                                  <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                                  ungrounded
                                </span>
                              ) : null}
                              {hasPermDenied && (
                                <span className="inline-flex items-center gap-1 rounded-full border border-warn/40 bg-warn/10 px-2 py-0.5 font-mono text-[10px] text-warn">
                                  <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                                  permission_denied
                                </span>
                              )}
                            </div>
                          )}
                        </div>

                        <p className="whitespace-pre-wrap text-sm leading-relaxed text-text">
                          {turn.role === "assistant"
                            ? renderSafeInlineText(turn.content)
                            : turn.content}
                        </p>

                        {/* Click-to-Expand Tool-Trace Drawer (§14.2) */}
                        {turn.toolTrace && turn.toolTrace.length > 0 && (
                          <div className="mt-3 space-y-2">
                            {turn.toolTrace.map((trace, i) => (
                              <ExpandableDrawer
                                key={`${trace.tool}-${i}`}
                                summary={
                                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                                    <span className="flex items-center gap-2 font-mono font-semibold text-text">
                                      <Terminal
                                        className="h-3.5 w-3.5 text-accent"
                                        aria-hidden="true"
                                      />
                                      {trace.tool}
                                    </span>
                                    <div className="flex items-center gap-2">
                                      <OutcomeChip outcome={trace.status} />
                                      <span className="font-mono text-[11px] text-text-muted">
                                        {trace.took_ms}ms{trace.cached ? " · cached" : ""}
                                      </span>
                                    </div>
                                  </div>
                                }
                              >
                                <div className="space-y-2 text-[11px]">
                                  <div className="font-mono text-text-muted">
                                    source: {trace.source}
                                  </div>
                                  {trace.hint && (
                                    <div className="rounded border border-warn/30 bg-warn/10 px-2.5 py-1.5 font-mono text-warn">
                                      hint: {trace.hint}
                                    </div>
                                  )}
                                  {trace.data && (
                                    <pre className="max-h-60 overflow-auto rounded-lg border border-border bg-bg p-3 font-mono text-[11px] text-text">
                                      {JSON.stringify(trace.data, null, 2)}
                                    </pre>
                                  )}
                                </div>
                              </ExpandableDrawer>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}

                  {askMutation.isPending && <SkeletonCard lines={2} />}
                </div>
              )}
            </div>

            {/* Prompt Input */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                sendQuestion(input);
              }}
              className="mt-5 flex flex-col gap-2 border-t border-border pt-4 sm:flex-row"
            >
              <input
                aria-label="Ask hardware desk question"
                type="text"
                minLength={2}
                maxLength={600}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder={`Ask hardware question against ${profile}…`}
                className="flex-1 rounded-xl border border-border bg-bg px-3.5 py-2.5 text-xs text-text placeholder:text-text-muted"
              />
              <button
                type="submit"
                disabled={askMutation.isPending || input.trim().length < 2}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-accent px-5 py-2.5 text-xs font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" aria-hidden="true" />
                {askMutation.isPending ? "Inspecting…" : "Ask Hardware Desk"}
              </button>
            </form>
          </ValmoraPanel>

          <CurlSnippet
            title="Inspect hardware capabilities & CLI usage"
            command={`curl -s "${API_BASE_URL}/api/v1/hardware/capabilities?mode=fixture&profile=${profile}"`}
          />
        </div>

        {/* Right Capability Discovery Sidebar */}
        <ValmoraPanel className="p-5 lg:col-span-4">
          <div className="flex items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-text">
              <Wrench className="h-4 w-4 text-accent" aria-hidden="true" />
              Read-Only Tool Registry ({tools.length})
            </h2>
          </div>
          <p className="mt-1 text-xs text-text-muted">
            Discovered per environment — missing/unavailable tools are hidden from the LLM tool
            schema.
          </p>

          <div className="mt-4 space-y-2">
            {toolsQuery.isLoading ? (
              <SkeletonCard lines={4} />
            ) : (
              tools.map((t) => (
                <ExpandableDrawer
                  key={t.name}
                  summary={
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-medium text-text">{t.name}</span>
                      <OutcomeChip
                        outcome={t.available ? "ok" : "dropped"}
                        label={t.available ? (t.requires_root ? "root/ok" : "ready") : "absent"}
                      />
                    </div>
                  }
                >
                  <div className="space-y-1 text-[11px]">
                    <p className="text-text-muted">{t.description}</p>
                    <div className="font-mono text-text">source: {t.source}</div>
                    {t.unavailable_reason && (
                      <div className="font-mono text-warn">note: {t.unavailable_reason}</div>
                    )}
                  </div>
                </ExpandableDrawer>
              ))
            )}
          </div>
        </ValmoraPanel>
      </div>
    </div>
  );
}
