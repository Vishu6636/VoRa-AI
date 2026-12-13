"use client";

import { useQuery } from "@tanstack/react-query";
import { BarChart3 } from "lucide-react";
import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  ErrorState,
  ExpandableDrawer,
  ScoreBar,
  SkeletonCard,
  ValmoraPanel,
} from "@/components/ui/primitives";
import { voraApi } from "@/lib/api/client";
import { formatPercent, formatScore } from "@/lib/utils";

export default function MetricsPage() {
  const [selectedAgent, setSelectedAgent] = useState("phonepe");

  const overviewQuery = useQuery({
    queryKey: ["metrics-overview"],
    queryFn: () => voraApi.getMetricsOverview(),
  });

  const agentMetricsQuery = useQuery({
    queryKey: ["agent-metrics", selectedAgent],
    queryFn: () => voraApi.getAgentMetrics(selectedAgent),
    enabled: Boolean(selectedAgent),
  });

  if (overviewQuery.isLoading) {
    return (
      <div className="space-y-4">
        <SkeletonCard lines={3} />
        <SkeletonCard lines={4} />
      </div>
    );
  }

  if (overviewQuery.isError || !overviewQuery.data) {
    return (
      <ErrorState
        message={
          overviewQuery.error instanceof Error
            ? overviewQuery.error.message
            : "Metrics unavailable"
        }
        onRetry={() => void overviewQuery.refetch()}
      />
    );
  }

  const m = overviewQuery.data;
  const ag = agentMetricsQuery.data;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold text-text">
          <BarChart3 className="h-6 w-6 text-accent" aria-hidden="true" />
          Platform Telemetry &amp; Beta Feedback Weights
        </h1>
        <p className="mt-1 text-sm text-text-muted">
          Live routing precision, delivery reliability, and Bayesian Beta(2,2) engagement tuning.
        </p>
      </div>

      {/* KPI Tiles */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <ValmoraPanel className="p-4">
          <div className="text-[11px] uppercase text-text-muted">Posts Routed / Blocked</div>
          <div className="mt-1 font-mono text-2xl font-bold text-text">
            {m.routed_posts} <span className="text-sm text-danger">/ {m.blocked_posts}</span>
          </div>
        </ValmoraPanel>
        <ValmoraPanel className="p-4">
          <div className="text-[11px] uppercase text-text-muted">Notify Rate</div>
          <div className="mt-1 font-mono text-2xl font-bold text-accent">
            {formatPercent(m.notify_rate)}
          </div>
        </ValmoraPanel>
        <ValmoraPanel className="p-4">
          <div className="text-[11px] uppercase text-text-muted">Engagement Rate</div>
          <div className="mt-1 font-mono text-2xl font-bold text-ok">
            {formatPercent(m.engagement_rate)}
          </div>
        </ValmoraPanel>
        <ValmoraPanel className="p-4">
          <div className="text-[11px] uppercase text-text-muted">Delivery Success</div>
          <div className="mt-1 font-mono text-2xl font-bold text-text">
            {formatPercent(m.delivery_success_rate)}
          </div>
          <div className="mt-0.5 font-mono text-[11px] text-text-muted">
            p95 routing: {m.p95_routing_ms}ms
          </div>
        </ValmoraPanel>
      </div>

      {/* Relevance Separation Chart Data */}
      <div className="grid gap-6 lg:grid-cols-12">
        <ValmoraPanel className="p-5 lg:col-span-8">
          <h2 className="text-sm font-semibold text-text">Daily Routing &amp; Engagement Volume</h2>
          <div className="mt-4 h-72 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={m.recent_daily || []}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.18)" />
                <XAxis dataKey="date" tick={{ fontSize: 11, fill: "#94a3b8" }} />
                <YAxis tick={{ fontSize: 11, fill: "#94a3b8" }} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "var(--surface)",
                    borderColor: "var(--border)",
                    color: "var(--text)",
                    borderRadius: "10px",
                    fontSize: "12px",
                  }}
                />
                <Legend wrapperStyle={{ fontSize: "12px" }} />
                <Bar dataKey="routed_posts" name="Routed Posts" fill="#38bdf8" radius={[4, 4, 0, 0]} />
                <Bar dataKey="notified" name="Notifications" fill="#a855f7" radius={[4, 4, 0, 0]} />
                <Bar dataKey="engaged" name="Engaged" fill="#34d399" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ValmoraPanel>

        <ValmoraPanel className="flex flex-col justify-between p-5 lg:col-span-4">
          <div className="space-y-4">
            <h2 className="text-sm font-semibold text-text">Relevance Score Separation</h2>
            <p className="text-xs leading-relaxed text-text-muted">
              Compares mean Stage 3 final scores for notifications that led to comments vs ignored
              deliveries.
            </p>
            <ScoreBar
              label="Avg Relevance (Engaged)"
              value={m.avg_relevance_engaged}
              tone="ok"
            />
            <ScoreBar
              label="Avg Relevance (Ignored)"
              value={m.avg_relevance_ignored}
              tone="warn"
            />
          </div>
          <div className="mt-4 rounded-xl border border-border bg-bg p-3 font-mono text-[11px] text-text-muted">
            total_notifications: {m.total_notifications} · active_agents: {m.active_agents}
          </div>
        </ValmoraPanel>
      </div>

      {/* Agent Weight Explorer */}
      <ValmoraPanel className="p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-text">Per-Agent Beta Posterior Weights</h2>
          <label htmlFor="metrics-agent-select" className="sr-only">
            Select agent for Beta feedback stats
          </label>
          <select
            id="metrics-agent-select"
            value={selectedAgent}
            onChange={(e) => setSelectedAgent(e.target.value)}
            className="rounded-xl border border-border bg-bg px-3 py-1.5 font-mono text-xs text-text"
          >
            <option value="phonepe">@phonepe</option>
            <option value="hdfc-bank">@hdfc-bank</option>
            <option value="flipkart">@flipkart</option>
            <option value="swiggy">@swiggy</option>
            <option value="zomato">@zomato</option>
            <option value="bajaj-auto">@bajaj-auto</option>
            <option value="makemytrip">@makemytrip</option>
            <option value="tata-power">@tata-power</option>
          </select>
        </div>

        <div className="mt-4 space-y-2.5">
          {agentMetricsQuery.isLoading ? (
            <SkeletonCard lines={2} />
          ) : ag ? (
            (ag.interests ?? []).map((it) => (
              <ExpandableDrawer
                key={it.subscription_id}
                defaultOpen
                summary={
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="font-semibold text-text">{it.label}</span>
                    <span className="font-mono text-accent">
                      weight={formatScore(it.weight, 3)} · eng={formatPercent(it.engagement_rate)}
                    </span>
                  </div>
                }
              >
                <div className="grid gap-3 sm:grid-cols-2">
                  <ScoreBar label="Beta Posterior Mean Rate" value={it.engagement_rate} tone="ok" />
                  <ScoreBar label="Avg Relevance Score" value={it.avg_relevance} tone="accent" />
                </div>
              </ExpandableDrawer>
            ))
          ) : null}
        </div>
      </ValmoraPanel>
    </div>
  );
}
