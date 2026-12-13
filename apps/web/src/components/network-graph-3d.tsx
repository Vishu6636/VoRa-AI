"use client";

import { Html, Line, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame } from "@react-three/fiber";
import { useTheme } from "next-themes";
import { useMemo, useRef } from "react";
import type * as THREE from "three";
import type { GraphEdge, GraphNode } from "@/lib/api/types";

interface NodeVec {
  node: GraphNode;
  pos: [number, number, number];
}

function AgentSphere({
  item,
  selected,
  connected,
  onSelect,
  isDark,
}: {
  item: NodeVec;
  selected: boolean;
  connected: boolean;
  onSelect: (id: string) => void;
  isDark: boolean;
}) {
  const ringRef = useRef<THREE.Mesh>(null);
  const scale = 0.28 + Math.min(0.24, item.node.notified_count * 0.04);

  useFrame((_state, delta) => {
    if (ringRef.current && selected) {
      ringRef.current.rotation.z += delta * 1.4;
    }
  });

  const color = selected
    ? "#38bdf8"
    : connected
      ? "#34d399"
      : item.node.notified_count > 0
        ? "#818cf8"
        : isDark
          ? "#64748b"
          : "#475569";

  return (
    <group position={item.pos}>
      <mesh
        onClick={(e) => {
          e.stopPropagation();
          onSelect(item.node.id);
        }}
        onPointerOver={() => {
          document.body.style.cursor = "pointer";
        }}
        onPointerOut={() => {
          document.body.style.cursor = "auto";
        }}
      >
        <sphereGeometry args={[scale, 28, 28]} />
        <meshStandardMaterial
          color={color}
          emissive={color}
          emissiveIntensity={selected ? 0.65 : connected ? 0.3 : 0.12}
          roughness={0.3}
          metalness={0.4}
        />
      </mesh>

      {selected && (
        <mesh ref={ringRef} rotation={[Math.PI / 2, 0, 0]}>
          <ringGeometry args={[scale + 0.1, scale + 0.16, 36]} />
          <meshBasicMaterial color="#38bdf8" side={2} />
        </mesh>
      )}

      <Html position={[0, scale + 0.26, 0]} center distanceFactor={9}>
        <button
          type="button"
          onClick={() => onSelect(item.node.id)}
          className={`whitespace-nowrap rounded-md border px-2 py-0.5 font-mono text-[10px] font-semibold shadow-sm transition ${
            selected
              ? "border-accent bg-surface text-accent"
              : "border-border bg-surface/90 text-text hover:border-accent"
          }`}
        >
          @{item.node.handle} ({item.node.notified_count})
        </button>
      </Html>
    </group>
  );
}

export default function NetworkGraph3D({
  nodes,
  edges,
  selectedId,
  onSelect,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme !== "light";

  const nodePositions = useMemo(() => {
    const map = new Map<string, NodeVec>();
    const radius = 3.2;
    nodes.forEach((node, idx) => {
      const angle = (idx / Math.max(1, nodes.length)) * Math.PI * 2;
      const yOffset = ((idx % 3) - 1) * 0.75;
      map.set(node.id, {
        node,
        pos: [
          Number((Math.cos(angle) * radius).toFixed(3)),
          Number(yOffset.toFixed(3)),
          Number((Math.sin(angle) * radius).toFixed(3)),
        ],
      });
    });
    return map;
  }, [nodes]);

  const connectedIds = useMemo(() => {
    const set = new Set<string>();
    if (!selectedId) return set;
    for (const edge of edges) {
      if (edge.source === selectedId) set.add(edge.target);
      if (edge.target === selectedId) set.add(edge.source);
    }
    return set;
  }, [edges, selectedId]);

  const items = useMemo(() => Array.from(nodePositions.values()), [nodePositions]);

  return (
    <div
      className="h-[440px] w-full overflow-hidden rounded-xl border border-border bg-bg"
      aria-label="Interactive 3D Agent Network Graph — click a node to inspect"
    >
      <Canvas camera={{ position: [0, 3.6, 7.2], fov: 46 }} dpr={[1, 2]}>
        <color attach="background" args={[isDark ? "#06090f" : "#f6f8fb"]} />
        <ambientLight intensity={0.75} />
        <pointLight position={[6, 6, 6]} intensity={1.4} color="#38bdf8" />
        <pointLight position={[-6, -4, -6]} intensity={0.8} color="#34d399" />

        {edges.map((edge) => {
          const src = nodePositions.get(edge.source);
          const dst = nodePositions.get(edge.target);
          if (!src || !dst) return null;
          const highlighted =
            !selectedId || edge.source === selectedId || edge.target === selectedId;
          const color = edge.kind === "follow" ? "#34d399" : "#38bdf8";

          return (
            <Line
              key={edge.id}
              points={[src.pos, dst.pos]}
              color={color}
              lineWidth={highlighted ? 2.2 : 0.9}
              transparent
              opacity={highlighted ? Math.max(0.45, edge.score) : 0.16}
            />
          );
        })}

        {items.map((item) => (
          <AgentSphere
            key={item.node.id}
            item={item}
            selected={selectedId === item.node.id}
            connected={connectedIds.has(item.node.id)}
            onSelect={onSelect}
            isDark={isDark}
          />
        ))}

        <OrbitControls
          enablePan={false}
          minDistance={3.8}
          maxDistance={12}
          autoRotate={!selectedId}
          autoRotateSpeed={0.65}
        />
      </Canvas>
    </div>
  );
}
