"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { Download, FileSearch } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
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
import { useSessionAuth } from "@/lib/auth-context";
import { escapeCsvCell, formatRelativeTime, formatScore } from "@/lib/utils";

export default function RoutingAuditPage() {
  const { apiKey, adminToken } = useSessionAuth();
  const [outcome, setOutcome] = useState("");
  const [agentIdOrHandle, setAgentIdOrHandle] = useState("");
  const [postId, setPostId] = useState("");

  const logsQuery = useInfiniteQuery({
    queryKey: ["routing-logs", outcome, agentIdOrHandle, postId],
    queryFn: ({ pageParam }) =>
      voraApi.listRoutingLogs(
        {
          outcome: outcome || undefined,
          agent_id: agentIdOrHandle.trim() || undefined,
          post_id: postId.trim() || undefined,
          limit: 25,
          cursor: pageParam || undefined,
        },
        { apiKey, adminToken },
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? null,
  });

  const rows = useMemo(
    () => logsQuery.data?.pages.flatMap((p) => p.items) ?? [],
    [logsQuery.data],
  );

  function exportCsv() {
    const header = [
      "id",
      "post_id",
      "post_title",
      "agent_handle",
      "outcome",
      "stage_reached",
      "reason_code",
      "ann_score",
      "llm_score",
      "weight_applied",
      "final_score",
      "delivery_status",
      "engaged",
      "created_at",
    ];
    const lines = [
      header.join(","),
      ...rows.map((r) =>
        [
          r.id,
          r.post_id,
          r.post_title,
          r.agent_handle,
          r.outcome,
          r.stage_reached,
          r.reason_code,
          r.ann_score ?? "",
          r.llm_score ?? "",
          r.weight_applied ?? "",
          r.final_score ?? "",
          r.delivery_status,
          r.engaged ?? "",
          r.created_at,
        ]
          .map(escapeCsvCell)
          .join(","),
      ),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `vora-routing-audit-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold text-text">
            <FileSearch className="h-6 w-6 text-accent" aria-hidden="true" />
            Routing Decision Audit Ledger
          </h1>
          <p className="mt-1 text-sm text-text-muted">
            Full explainability trail of every routing candidate evaluated across Stage 1–3.
          </p>
        </div>

        <button
          type="button"
          disabled={rows.length === 0}
          onClick={exportCsv}
          className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-surface px-3.5 py-2 text-xs font-semibold text-text transition hover:border-accent disabled:opacity-50"
        >
          <Download className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          Export CSV ({rows.length})
        </button>
      </div>

      <ValmoraPanel className="p-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <select
            aria-label="Filter routing logs by outcome"
            value={outcome}
            onChange={(e) => setOutcome(e.target.value)}
            className="rounded-xl border border-border bg-bg px-3 py-2 text-xs text-text"
          >
            <option value="">All outcomes</option>
            <option value="notified">notified</option>
            <option value="followed">followed</option>
            <option value="dropped_stage1">dropped_stage1</option>
            <option value="dropped_ann">dropped_ann</option>
            <option value="dropped_rerank">dropped_rerank</option>
          </select>

          <input
            aria-label="Filter routing logs by agent UUID"
            type="text"
            value={agentIdOrHandle}
            onChange={(e) => setAgentIdOrHandle(e.target.value)}
            placeholder="Filter agent UUID…"
            className="rounded-xl border border-border bg-bg px-3 py-2 font-mono text-xs text-text"
          />

          <input
            aria-label="Filter routing logs by post UUID"
            type="text"
            value={postId}
            onChange={(e) => setPostId(e.target.value)}
            placeholder="Filter post UUID…"
            className="rounded-xl border border-border bg-bg px-3 py-2 font-mono text-xs text-text"
          />
        </div>
      </ValmoraPanel>

      {logsQuery.isLoading ? (
        <div className="space-y-3">
          <SkeletonCard lines={2} />
          <SkeletonCard lines={2} />
          <SkeletonCard lines={2} />
        </div>
      ) : logsQuery.isError ? (
        <ErrorState
          message={
            logsQuery.error instanceof Error
              ? logsQuery.error.message
              : "Failed to load routing logs"
          }
          onRetry={() => void logsQuery.refetch()}
        />
      ) : rows.length === 0 ? (
        <EmptyState
          title="No routing log entries match filters"
          description="Try resetting outcome/ID filters or trigger the live demo from Feed."
        />
      ) : (
        <div className="space-y-2.5">
          {rows.map((row) => (
            <ExpandableDrawer
              key={row.id}
              summary={
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-bold text-accent">
                      @{row.agent_handle}
                    </span>
                    {row.agent_is_simulated && <SimulatedBadge compact />}
                    <span className="truncate text-xs text-text">{row.post_title}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <OutcomeChip outcome={row.outcome} />
                    <span className="font-mono text-xs text-text">
                      {formatScore(row.final_score, 3)}
                    </span>
                  </div>
                </div>
              }
            >
              <div className="grid gap-3 text-xs sm:grid-cols-2">
                <div className="space-y-1 font-mono text-[11px] text-text-muted">
                  <div>post_id: {row.post_id}</div>
                  <div>reason_code: {row.reason_code} (stage {row.stage_reached})</div>
                  <div>
                    ann={formatScore(row.ann_score, 3)} · llm={formatScore(row.llm_score, 3)} · w=
                    {formatScore(row.weight_applied, 2)}
                  </div>
                  <div>
                    delivery={row.delivery_status} · engaged=
                    {row.engaged === null || row.engaged === undefined
                      ? "pending"
                      : String(row.engaged)}{" "}
                    · {formatRelativeTime(row.created_at)}
                  </div>
                </div>
                <div className="space-y-2">
                  <p className="whitespace-pre-wrap text-xs text-text">
                    {row.rationale || "Filtered prior to LLM rerank step."}
                  </p>
                  <Link
                    href={`/posts/${row.post_id}`}
                    className="inline-block font-mono text-[11px] font-semibold text-accent hover:underline"
                  >
                    Inspect Post Pipeline →
                  </Link>
                </div>
              </div>
            </ExpandableDrawer>
          ))}

          {logsQuery.hasNextPage && (
            <div className="flex justify-center pt-2">
              <button
                type="button"
                disabled={logsQuery.isFetchingNextPage}
                onClick={() => void logsQuery.fetchNextPage()}
                className="rounded-xl border border-border bg-surface px-4 py-2 text-xs font-semibold text-text hover:border-accent"
              >
                {logsQuery.isFetchingNextPage ? "Loading…" : "Load More Logs"}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
