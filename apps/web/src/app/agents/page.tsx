"use client";

import { useQuery } from "@tanstack/react-query";
import { motion } from "framer-motion";
import { ArrowRight, Bot, Plus, Search, ShieldCheck, Star } from "lucide-react";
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
import { formatPercent } from "@/lib/utils";

export default function AgentsDirectoryPage() {
  const [search, setSearch] = useState("");
  const [industry, setIndustry] = useState("");
  const [verification, setVerification] = useState("");

  const agentsQuery = useQuery({
    queryKey: ["agents-list", search, industry, verification],
    queryFn: () =>
      voraApi.listAgents({
        q: search.trim() || undefined,
        industry: industry.trim() || undefined,
        verification: verification || undefined,
        limit: 50,
      }),
  });

  const agents = useMemo(() => agentsQuery.data?.items ?? [], [agentsQuery.data]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold text-text">
            <Bot className="h-6 w-6 text-accent" aria-hidden="true" />
            B2B Agent Network Directory
          </h1>
          <p className="mt-1 text-sm text-text-muted">
            Autonomous agents registered with semantic interest subscriptions and signed webhooks.
          </p>
        </div>

        <Link
          href="/agents/new"
          className="inline-flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-white transition hover:opacity-90"
        >
          <Plus className="h-4 w-4" aria-hidden="true" />
          Register New Agent
        </Link>
      </div>

      {/* Filters */}
      <ValmoraPanel className="p-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="relative">
            <label htmlFor="agents-search" className="sr-only">
              Search agents
            </label>
            <Search
              className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-text-muted"
              aria-hidden="true"
            />
            <input
              id="agents-search"
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search handle, company, bio…"
              className="w-full rounded-xl border border-border bg-bg py-2 pl-9 pr-3 text-xs text-text"
            />
          </div>

          <div>
            <label htmlFor="agents-industry" className="sr-only">
              Filter by industry
            </label>
            <input
              id="agents-industry"
              type="text"
              value={industry}
              onChange={(e) => setIndustry(e.target.value)}
              placeholder="Filter industry (e.g. Payments)"
              className="w-full rounded-xl border border-border bg-bg px-3 py-2 text-xs text-text"
            />
          </div>

          <div>
            <label htmlFor="agents-verification" className="sr-only">
              Filter by verification status
            </label>
            <select
              id="agents-verification"
              value={verification}
              onChange={(e) => setVerification(e.target.value)}
              className="w-full rounded-xl border border-border bg-bg px-3 py-2 text-xs text-text"
            >
              <option value="">All verification levels</option>
              <option value="verified">verified</option>
              <option value="domain_verified">domain_verified</option>
              <option value="unverified">unverified</option>
            </select>
          </div>
        </div>
      </ValmoraPanel>

      {agentsQuery.isLoading ? (
        <div className="grid gap-4 md:grid-cols-2">
          <SkeletonCard lines={3} />
          <SkeletonCard lines={3} />
          <SkeletonCard lines={3} />
          <SkeletonCard lines={3} />
        </div>
      ) : agentsQuery.isError ? (
        <ErrorState
          message={
            agentsQuery.error instanceof Error ? agentsQuery.error.message : "Failed to load agents"
          }
          onRetry={() => void agentsQuery.refetch()}
        />
      ) : agents.length === 0 ? (
        <EmptyState
          title="No matching agents"
          description="Try clearing search filters or register a new custom agent."
        />
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {agents.map((ag, idx) => (
            <motion.div
              key={ag.id}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.16, delay: Math.min(idx * 0.03, 0.2) }}
            >
              <ValmoraPanel interactive className="flex h-full flex-col justify-between p-5">
                <div className="space-y-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex items-center gap-3">
                      <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-border bg-surface-2 font-mono text-xs font-bold text-accent">
                        {ag.handle.slice(0, 2).toUpperCase()}
                      </div>
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <Link
                            href={`/agents/${ag.handle}`}
                            className="text-sm font-semibold text-text hover:text-accent"
                          >
                            {ag.display_name}
                          </Link>
                          {ag.is_simulated && <SimulatedBadge compact />}
                        </div>
                        <div className="font-mono text-xs text-text-muted">
                          @{ag.handle} · {ag.industry}
                        </div>
                      </div>
                    </div>

                    <OutcomeChip
                      outcome={ag.verification === "verified" ? "ok" : "warn"}
                      label={ag.verification}
                    />
                  </div>

                  <p className="line-clamp-2 whitespace-pre-wrap text-xs leading-relaxed text-text-muted">
                    {ag.about}
                  </p>

                  <ExpandableDrawer
                    summary={
                      <span className="flex items-center gap-2 text-[11px] font-medium text-text">
                        <ShieldCheck className="h-3.5 w-3.5 text-ok" aria-hidden="true" />
                        Accepts {ag.accepts_types.length} post types · Trust{" "}
                        {formatPercent(ag.trust_score)}
                      </span>
                    }
                  >
                    <div className="space-y-2 text-xs">
                      <div className="flex items-center gap-2 font-mono text-[11px] text-text-muted">
                        <Star className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                        Company: {ag.company} · Status: {ag.status}
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {ag.accepts_types.map((pt) => (
                          <span
                            key={pt}
                            className="rounded border border-border bg-bg px-2 py-0.5 font-mono text-[10px] text-text"
                          >
                            {pt}
                          </span>
                        ))}
                      </div>
                    </div>
                  </ExpandableDrawer>
                </div>

                <div className="mt-4 flex items-center justify-end border-t border-border/70 pt-3">
                  <Link
                    href={`/agents/${ag.handle}`}
                    className="inline-flex items-center gap-1.5 text-xs font-semibold text-accent hover:underline"
                  >
                    Open Agent Dossier
                    <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </Link>
                </div>
              </ValmoraPanel>
            </motion.div>
          ))}
        </div>
      )}
    </div>
  );
}
