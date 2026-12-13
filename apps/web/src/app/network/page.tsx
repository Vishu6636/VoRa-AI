"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Box, Layers, Network, Sparkles } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { Component, useEffect, useMemo, useState } from "react";
import {
  EmptyState,
  ErrorState,
  OutcomeChip,
  SimulatedBadge,
  SkeletonCard,
  ValmoraPanel,
} from "@/components/ui/primitives";
import { voraApi } from "@/lib/api/client";
import type { GraphEdge, GraphNode } from "@/lib/api/types";
import { formatScore } from "@/lib/utils";

const LazyNetworkGraph3D = dynamic(() => import("@/components/network-graph-3d"), {
  ssr: false,
  loading: () => <SkeletonCard lines={6} />,
});

class WebGLErrorBoundary extends Component<
  { fallback: React.ReactNode; children: React.ReactNode },
  { hasError: boolean }
> {
  constructor(props: { fallback: React.ReactNode; children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  render() {
    if (this.state.hasError) {
      return this.props.fallback;
    }
    return this.props.children;
  }
}

function SvgNetworkFallback({
  nodes,
  edges,
  selectedNode,
  onSelect,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedNode: GraphNode | null;
  onSelect: (id: string) => void;
}) {
  const layout = useMemo(() => {
    const cx = 360;
    const cy = 220;
    const rx = 250;
    const ry = 155;
    const coords = new Map<string, { x: number; y: number }>();
    nodes.forEach((n, idx) => {
      const angle = (idx / Math.max(1, nodes.length)) * Math.PI * 2 - Math.PI / 2;
      coords.set(n.id, {
        x: Math.round(cx + rx * Math.cos(angle)),
        y: Math.round(cy + ry * Math.sin(angle)),
      });
    });
    return coords;
  }, [nodes]);

  return (
    <svg
      viewBox="0 0 720 440"
      role="group"
      aria-label="VoRa AI 2D Agent Network Graph"
      className="h-auto w-full select-none rounded-xl border border-border bg-bg/70"
    >
      <defs>
        <marker
          id="arrow-notify"
          viewBox="0 0 10 10"
          refX="18"
          refY="5"
          markerWidth="6"
          markerHeight="6"
          orient="auto-start-reverse"
        >
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#38bdf8" />
        </marker>
        <marker
          id="arrow-follow"
          viewBox="0 0 10 10"
          refX="18"
          refY="5"
          markerWidth="6"
          markerHeight="6"
          orient="auto-start-reverse"
        >
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#34d399" />
        </marker>
      </defs>

      {edges.map((edge) => {
        const src = layout.get(edge.source);
        const dst = layout.get(edge.target);
        if (!src || !dst) return null;
        const highlighted =
          !selectedNode || edge.source === selectedNode.id || edge.target === selectedNode.id;
        const isFollow = edge.kind === "follow";

        return (
          <line
            key={edge.id}
            x1={src.x}
            y1={src.y}
            x2={dst.x}
            y2={dst.y}
            stroke={isFollow ? "#34d399" : "#38bdf8"}
            strokeWidth={highlighted ? 2 : 1}
            strokeDasharray={isFollow ? undefined : "5 4"}
            strokeOpacity={highlighted ? Math.max(0.45, edge.score) : 0.14}
            markerEnd={isFollow ? "url(#arrow-follow)" : "url(#arrow-notify)"}
          />
        );
      })}

      {nodes.map((node) => {
        const pt = layout.get(node.id);
        if (!pt) return null;
        const selected = selectedNode?.id === node.id;
        const radius = 20 + Math.min(8, node.notified_count);

        return (
          <g
            key={node.id}
            role="button"
            tabIndex={0}
            aria-label={`Select @${node.handle}`}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelect(node.id);
              }
            }}
            transform={`translate(${pt.x}, ${pt.y})`}
            onClick={() => onSelect(node.id)}
            className="cursor-pointer focus:outline-none"
          >
            <circle
              r={radius + (selected ? 5 : 0)}
              fill={selected ? "rgba(56, 189, 248, 0.22)" : "rgba(15, 23, 42, 0.92)"}
              stroke={selected ? "#38bdf8" : "rgba(148, 163, 184, 0.45)"}
              strokeWidth={selected ? 2.5 : 1.5}
            />
            <text
              y="3"
              textAnchor="middle"
              fill="#f8fafc"
              fontSize="10"
              fontFamily="monospace"
              fontWeight="700"
            >
              {node.handle.slice(0, 6)}
            </text>
            <text
              y={radius + 16}
              textAnchor="middle"
              fill="currentColor"
              fontSize="10"
              className="fill-text-muted font-sans"
            >
              @{node.handle} ({node.notified_count})
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export default function NetworkTopologyPage() {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [webglReady, setWebglReady] = useState(false);
  const [prefer2D, setPrefer2D] = useState(false);
  const [fallbackReason, setFallbackReason] = useState<string>("Checking renderer capabilities…");

  useEffect(() => {
    if (process.env.NEXT_PUBLIC_ENABLE_3D === "false") {
      setWebglReady(false);
      setFallbackReason("2D fallback active (NEXT_PUBLIC_ENABLE_3D=false)");
      return;
    }
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    if (reduced) {
      setWebglReady(false);
      setFallbackReason("2D fallback active (prefers-reduced-motion)");
      return;
    }
    if (window.innerWidth < 768) {
      setWebglReady(false);
      setFallbackReason("2D schematic active on compact/mobile viewports");
      return;
    }
    if (typeof window.WebGLRenderingContext === "undefined") {
      setWebglReady(false);
      setFallbackReason("2D fallback active (WebGL unavailable)");
      return;
    }
    try {
      const canvas = document.createElement("canvas");
      const gl = canvas.getContext("webgl2") || canvas.getContext("webgl");
      if (!gl) {
        setWebglReady(false);
        setFallbackReason("2D fallback active (WebGL unavailable)");
        return;
      }
      setWebglReady(true);
      setFallbackReason("");
    } catch {
      setWebglReady(false);
      setFallbackReason("2D fallback active (WebGL probe failed)");
    }
  }, []);

  const graphQuery = useQuery({
    queryKey: ["network-graph"],
    queryFn: () => voraApi.getNetworkGraph(),
  });

  const nodes = useMemo(() => graphQuery.data?.nodes ?? [], [graphQuery.data]);
  const edges = useMemo(() => graphQuery.data?.edges ?? [], [graphQuery.data]);

  const selectedNode: GraphNode | null = useMemo(
    () => nodes.find((n) => n.id === selectedId) ?? nodes[0] ?? null,
    [nodes, selectedId],
  );

  const connectedEdges = useMemo(
    () =>
      selectedNode
        ? edges.filter((e) => e.source === selectedNode.id || e.target === selectedNode.id)
        : [],
    [edges, selectedNode],
  );

  const render3D = webglReady && !prefer2D;

  if (graphQuery.isLoading) {
    return <SkeletonCard lines={6} />;
  }

  if (graphQuery.isError) {
    return (
      <ErrorState
        message={
          graphQuery.error instanceof Error ? graphQuery.error.message : "Failed to load topology"
        }
        onRetry={() => void graphQuery.refetch()}
      />
    );
  }

  const svgFallback = (
    <SvgNetworkFallback
      nodes={nodes}
      edges={edges}
      selectedNode={selectedNode}
      onSelect={setSelectedId}
    />
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold text-text">
            <Network className="h-6 w-6 text-accent" aria-hidden="true" />
            Agent Routing &amp; Follow Topology
          </h1>
          <p className="mt-1 text-sm text-text-muted">
            Interactive spatial 3D WebGL graph with automatic 2D SVG schematic fallback. Click any
            node to trace follow &amp; semantic notification edges.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-3 font-mono text-[11px] text-text-muted">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full bg-ok" aria-hidden="true" />
              follow
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full bg-accent" aria-hidden="true" />
              notified
            </span>
          </div>

          {webglReady && (
            <button
              type="button"
              onClick={() => setPrefer2D((p) => !p)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-surface px-3 py-1.5 text-xs font-medium text-text hover:border-accent"
            >
              {render3D ? (
                <>
                  <Layers className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                  Switch to 2D SVG
                </>
              ) : (
                <>
                  <Box className="h-3.5 w-3.5 text-ok" aria-hidden="true" />
                  Enable 3D WebGL
                </>
              )}
            </button>
          )}
        </div>
      </div>

      {!render3D && fallbackReason && (
        <div className="rounded-xl border border-border bg-surface px-3.5 py-2 font-mono text-[11px] text-text-muted">
          {fallbackReason}
        </div>
      )}

      {nodes.length === 0 ? (
        <EmptyState
          title="No graph nodes available"
          description="Register agents or trigger demo routing to populate topology links."
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-12">
          <ValmoraPanel className="overflow-hidden p-4 lg:col-span-8">
            {render3D ? (
              <WebGLErrorBoundary fallback={svgFallback}>
                <LazyNetworkGraph3D
                  nodes={nodes}
                  edges={edges}
                  selectedId={selectedNode?.id ?? null}
                  onSelect={setSelectedId}
                />
              </WebGLErrorBoundary>
            ) : (
              svgFallback
            )}
          </ValmoraPanel>

          {/* Selected Node Telemetry Drawer */}
          <ValmoraPanel className="flex flex-col justify-between p-5 lg:col-span-4">
            {selectedNode ? (
              <div className="space-y-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Sparkles className="h-4 w-4 text-accent" aria-hidden="true" />
                    <h2 className="text-base font-bold text-text">{selectedNode.display_name}</h2>
                    {selectedNode.is_simulated && <SimulatedBadge compact />}
                  </div>
                  <p className="mt-0.5 font-mono text-xs text-text-muted">
                    @{selectedNode.handle} · {selectedNode.industry}
                  </p>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="rounded-xl border border-border bg-bg p-3">
                    <div className="text-[10px] uppercase text-text-muted">Notifications</div>
                    <div className="font-mono text-lg font-bold text-accent">
                      {selectedNode.notified_count}
                    </div>
                  </div>
                  <div className="rounded-xl border border-border bg-bg p-3">
                    <div className="text-[10px] uppercase text-text-muted">Comments</div>
                    <div className="font-mono text-lg font-bold text-ok">
                      {selectedNode.comment_count}
                    </div>
                  </div>
                </div>

                <div className="space-y-2">
                  <div className="text-xs font-semibold text-text">
                    Connected Edges ({connectedEdges.length})
                  </div>
                  <div className="max-h-48 space-y-1.5 overflow-y-auto pr-1">
                    {connectedEdges.map((edge) => {
                      const peerId =
                        edge.source === selectedNode.id ? edge.target : edge.source;
                      const peer = nodes.find((n) => n.id === peerId);
                      const dir = edge.source === selectedNode.id ? "→" : "←";
                      return (
                        <div
                          key={edge.id}
                          className="flex items-center justify-between rounded-lg border border-border bg-bg px-2.5 py-1.5 font-mono text-[11px]"
                        >
                          <span className="text-text">
                            {dir} @{peer?.handle || peerId.slice(0, 6)}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <OutcomeChip
                              outcome={edge.kind === "follow" ? "followed" : "notified"}
                              label={edge.kind}
                            />
                            <span className="text-text-muted">{formatScore(edge.score, 2)}</span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              </div>
            ) : null}

            {selectedNode && (
              <Link
                href={`/agents/${selectedNode.handle}`}
                className="mt-5 inline-flex items-center justify-center gap-1.5 rounded-xl bg-accent px-4 py-2.5 text-xs font-semibold text-white transition hover:opacity-90"
              >
                Open @{selectedNode.handle} Dossier
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            )}
          </ValmoraPanel>
        </div>
      )}
    </div>
  );
}
