import React, { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, RefreshCw, Search, ZoomIn, ZoomOut } from "lucide-react";
import { apiClient } from "../api/client";
import type { GraphNode } from "../api/types";
import { useAppStore } from "../store/useAppStore";

const TYPE_COLORS: Record<string, string> = {
  Concept: "#2dd4bf",
  Product: "#4ade80",
  Summary: "#38bdf8",
  Work: "#818cf8",
  Organization: "#c084fc",
  Person: "#facc15",
  Place: "#f472b6",
  Event: "#fbbf24",
  Entity: "#94a3b8",
};

interface PositionedNode extends GraphNode {
  x: number;
  y: number;
  r: number;
  color: string;
}

export const GraphPage: React.FC = () => {
  const { activeKb, navigateToWikiPage } = useAppStore();
  const [search, setSearch] = useState("");
  const [hiddenTypes, setHiddenTypes] = useState<Set<string>>(new Set());
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);

  const graphQuery = useQuery({
    queryKey: ["kb-graph", activeKb],
    queryFn: () => apiClient.getGraph(activeKb),
    enabled: Boolean(activeKb),
    retry: false,
  });

  const { nodes, edges, adjacency } = useMemo(() => {
    const rawNodes = graphQuery.data?.nodes ?? [];
    const rawEdges = graphQuery.data?.edges ?? [];
    const q = search.trim().toLowerCase();

    const filteredNodes = rawNodes.filter(
      (n) =>
        !hiddenTypes.has(n.type) &&
        (!q || n.label.toLowerCase().includes(q) || n.id.toLowerCase().includes(q)),
    );

    // Deterministic golden-angle radial layout grouped by summaries (inner ring) and concepts/entities (outer ring)
    const width = 920;
    const height = 620;
    const cx = width / 2;
    const cy = height / 2;

    const summaries = filteredNodes.filter((n) => n.id.startsWith("summaries/"));
    const others = filteredNodes.filter((n) => !n.id.startsWith("summaries/"));

    const positioned: PositionedNode[] = [];
    summaries.forEach((n, idx) => {
      const angle = (2 * Math.PI * idx) / Math.max(1, summaries.length) - Math.PI / 2;
      const ring = Math.min(140, 75 + summaries.length * 6);
      positioned.push({
        ...n,
        x: cx + Math.cos(angle) * ring,
        y: cy + Math.sin(angle) * ring,
        r: 7 + Math.min(11, Math.sqrt((n.in || 0) + (n.out || 0)) * 2.2),
        color: TYPE_COLORS[n.type] ?? "#94a3b8",
      });
    });

    others.forEach((n, idx) => {
      const angle = idx * 2.399963229728653;
      const frac = (idx + 1) / Math.max(1, others.length);
      const radius = 175 + Math.sqrt(frac) * 125;
      positioned.push({
        ...n,
        x: cx + Math.cos(angle) * radius,
        y: cy + Math.sin(angle) * radius * 0.78,
        r: 5.5 + Math.min(10, Math.sqrt((n.in || 0) + (n.out || 0)) * 2.0),
        color: TYPE_COLORS[n.type] ?? "#94a3b8",
      });
    });

    const nodeMap = new Map(positioned.map((n) => [n.id, n]));
    const visibleEdges = rawEdges.filter((e) => nodeMap.has(e.source) && nodeMap.has(e.target));
    const adj = new Map<string, Set<string>>();
    for (const n of positioned) adj.set(n.id, new Set());
    for (const e of visibleEdges) {
      adj.get(e.source)?.add(e.target);
      adj.get(e.target)?.add(e.source);
    }

    return { nodes: positioned, edges: visibleEdges, adjacency: adj };
  }, [graphQuery.data, search, hiddenTypes]);

  const nodeById = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);
  const selectedNode = selectedId ? nodeById.get(selectedId) ?? null : null;
  const focusId = hoveredId ?? selectedId;

  const toggleType = (type: string) => {
    setHiddenTypes((prev) => {
      const next = new Set(prev);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-4 py-2.5 dark:border-slate-800 dark:bg-slate-900/70">
        <div className="flex items-center gap-3">
          <h1 className="text-sm font-bold">知识图谱</h1>
          <span className="font-mono text-xs text-slate-500">
            {nodes.length} 节点 · {edges.length} 关联
          </span>
        </div>

        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索节点..."
              className="rounded-lg border border-slate-200 bg-slate-50 py-1 pl-8 pr-2.5 text-xs outline-none focus:border-sky-500 dark:border-slate-700 dark:bg-slate-950"
            />
          </div>
          <button
            type="button"
            onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.15).toFixed(2))))}
            aria-label="缩小"
            className="rounded-lg border border-slate-200 p-1.5 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setZoom((z) => Math.min(2.2, Number((z + 0.15).toFixed(2))))}
            aria-label="放大"
            className="rounded-lg border border-slate-200 p-1.5 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => void graphQuery.refetch()}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            刷新
          </button>
        </div>
      </div>

      {/* Main Canvas + Inspector */}
      <div className="relative flex min-h-0 flex-1 overflow-hidden rounded-xl border border-slate-200 bg-slate-950 text-slate-100 dark:border-slate-800">
        {nodes.length === 0 ? (
          <div className="flex flex-1 items-center justify-center text-xs text-slate-400">
            {graphQuery.isLoading
              ? "正在构建知识图谱..."
              : "当前知识库暂无图谱节点，请先导入并编译文档。"}
          </div>
        ) : (
          <svg viewBox="0 0 920 620" className="h-full w-full flex-1 select-none">
            <g transform={`translate(${460 * (1 - zoom)}, ${310 * (1 - zoom)}) scale(${zoom})`}>
              {/* Directed Wikilink Edges */}
              {edges.map((edge, idx) => {
                const src = nodeById.get(edge.source);
                const tgt = nodeById.get(edge.target);
                if (!src || !tgt) return null;
                const hot = focusId && (edge.source === focusId || edge.target === focusId);
                return (
                  <line
                    key={idx}
                    x1={src.x}
                    y1={src.y}
                    x2={tgt.x}
                    y2={tgt.y}
                    stroke={hot ? "#2dd4bf" : "rgba(148,163,184,0.22)"}
                    strokeWidth={hot ? 1.8 : 0.9}
                    opacity={focusId && !hot ? 0.15 : 0.9}
                  />
                );
              })}

              {/* Nodes */}
              {nodes.map((node) => {
                const isSelected = node.id === selectedId;
                const isNeighbor =
                  !focusId || node.id === focusId || adjacency.get(focusId)?.has(node.id);
                return (
                  <g
                    key={node.id}
                    transform={`translate(${node.x}, ${node.y})`}
                    onMouseEnter={() => setHoveredId(node.id)}
                    onMouseLeave={() => setHoveredId(null)}
                    onClick={() => setSelectedId(node.id)}
                    onDoubleClick={() => navigateToWikiPage(node.id)}
                    className="cursor-pointer"
                    opacity={isNeighbor ? 1 : 0.25}
                  >
                    {isSelected && (
                      <circle
                        r={node.r + 5}
                        fill="none"
                        stroke={node.color}
                        strokeWidth={2}
                        strokeDasharray="3 3"
                      />
                    )}
                    <circle r={node.r} fill={node.color} />
                    <text
                      y={node.r + 13}
                      textAnchor="middle"
                      fill="#e2e8f0"
                      fontSize={10}
                      className="pointer-events-none font-mono"
                    >
                      {node.label.length > 20 ? `${node.label.slice(0, 19)}…` : node.label}
                    </text>
                  </g>
                );
              })}
            </g>
          </svg>
        )}

        {/* Bottom-left Type Legend */}
        {(graphQuery.data?.types ?? []).length > 0 && (
          <div className="absolute bottom-3 left-3 flex flex-wrap gap-1.5 rounded-xl border border-slate-800 bg-slate-900/85 p-2 backdrop-blur">
            {graphQuery.data?.types.map((t) => {
              const hidden = hiddenTypes.has(t);
              return (
                <button
                  key={t}
                  type="button"
                  onClick={() => toggleType(t)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-2 py-0.5 text-[11px] transition ${
                    hidden ? "opacity-35" : "bg-slate-800/80"
                  }`}
                >
                  <span
                    className="h-2.5 w-2.5 rounded-full"
                    style={{ backgroundColor: TYPE_COLORS[t] ?? "#94a3b8" }}
                  />
                  <span>{t}</span>
                </button>
              );
            })}
          </div>
        )}

        {/* Right Node Inspector */}
        {selectedNode && (
          <div className="w-72 shrink-0 space-y-3 overflow-y-auto border-l border-slate-800 bg-slate-900/95 p-4 text-xs">
            <div className="flex items-start justify-between gap-2">
              <div>
                <span
                  className="inline-block rounded-full px-2 py-0.5 text-[10px] font-semibold text-slate-950"
                  style={{ backgroundColor: selectedNode.color }}
                >
                  {selectedNode.type}
                </span>
                <h2 className="mt-1.5 text-sm font-bold">{selectedNode.label}</h2>
                <div className="font-mono text-[10px] text-slate-400">{selectedNode.id}</div>
              </div>
            </div>

            {selectedNode.description && (
              <p className="leading-relaxed text-slate-300">{selectedNode.description}</p>
            )}

            <div className="flex gap-3 font-mono text-[11px] text-slate-400">
              <span>入链：{selectedNode.in}</span>
              <span>出链：{selectedNode.out}</span>
            </div>

            <button
              type="button"
              onClick={() => navigateToWikiPage(selectedNode.id)}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-sky-600 px-3 py-2 text-xs font-medium text-white hover:bg-sky-500"
            >
              <ExternalLink className="h-3.5 w-3.5" />
              直达 Wiki 页编辑
            </button>

            {selectedNode.sources.length > 0 && (
              <div>
                <div className="mb-1 text-[11px] font-semibold text-slate-400">关联来源</div>
                <ul className="space-y-1 font-mono text-[11px] text-slate-300">
                  {selectedNode.sources.map((s) => (
                    <li key={s} className="truncate rounded bg-slate-800/80 px-2 py-1">
                      {s}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
