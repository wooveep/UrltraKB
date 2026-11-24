import React, { useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ExternalLink,
  Maximize2,
  MessageSquare,
  Network,
  RefreshCw,
  RotateCcw,
  Search,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { apiClient } from "../api/client";
import type { GraphNode } from "../api/types";
import { Badge, Button, EmptyState } from "../components/ui";
import { useAppStore } from "../store/useAppStore";

const SERENE_SPECTRUM_COLORS: Record<string, string> = {
  Summary: "#4E6D96",
  Concept: "#547B96",
  Work: "#6A6B9C",
  Product: "#5C8396",
  Organization: "#76729E",
  Person: "#4F8386",
  Event: "#5A76A0",
  Place: "#53857C",
  Entity: "#7B8798",
};

interface PositionedNode extends GraphNode {
  x: number;
  y: number;
  r: number;
  color: string;
}

export const GraphPage: React.FC = () => {
  const { activeKb, theme, navigateToWikiPage, focusContextInChat } = useAppStore();
  const [search, setSearch] = useState("");
  const [hiddenTypes, setHiddenTypes] = useState<Set<string>>(new Set());
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const dragRef = useRef<{
    active: boolean;
    startX: number;
    startY: number;
    origX: number;
    origY: number;
  }>({ active: false, startX: 0, startY: 0, origX: 0, origY: 0 });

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

    const width = 960;
    const height = 640;
    const cx = width / 2;
    const cy = height / 2;

    const summaries = filteredNodes.filter((n) => n.id.startsWith("summaries/"));
    const others = filteredNodes.filter((n) => !n.id.startsWith("summaries/"));

    const positioned: PositionedNode[] = [];
    summaries.forEach((n, idx) => {
      const angle = (2 * Math.PI * idx) / Math.max(1, summaries.length) - Math.PI / 2;
      const ring = Math.min(148, 82 + summaries.length * 6);
      positioned.push({
        ...n,
        x: cx + Math.cos(angle) * ring,
        y: cy + Math.sin(angle) * ring,
        r: 8.5 + Math.min(11, Math.sqrt((n.in || 0) + (n.out || 0)) * 2.2),
        color: SERENE_SPECTRUM_COLORS[n.type] ?? "#4E6D96",
      });
    });

    others.forEach((n, idx) => {
      const angle = idx * 2.399963229728653;
      const frac = (idx + 1) / Math.max(1, others.length);
      const radius = 160 + Math.sqrt(frac) * 115;
      positioned.push({
        ...n,
        x: cx + Math.cos(angle) * radius,
        y: cy + Math.sin(angle) * radius * 0.78,
        r: 6.5 + Math.min(10, Math.sqrt((n.in || 0) + (n.out || 0)) * 2.0),
        color: SERENE_SPECTRUM_COLORS[n.type] ?? "#547B96",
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
  const selectedNode = selectedId ? (nodeById.get(selectedId) ?? null) : null;
  const focusId = hoveredId ?? selectedId;

  const toggleType = (type: string) => {
    setHiddenTypes((prev) => {
      const next = new Set(prev);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });
  };

  const handlePointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if ((e.target as HTMLElement).closest("[data-graph-node]")) return;
    dragRef.current = {
      active: true,
      startX: e.clientX,
      startY: e.clientY,
      origX: pan.x,
      origY: pan.y,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!dragRef.current.active) return;
    const dx = (e.clientX - dragRef.current.startX) / zoom;
    const dy = (e.clientY - dragRef.current.startY) / zoom;
    setPan({ x: dragRef.current.origX + dx, y: dragRef.current.origY + dy });
  };

  const handlePointerUp = () => {
    dragRef.current.active = false;
  };

  const handleWheel = (e: React.WheelEvent<SVGSVGElement>) => {
    e.preventDefault();
    const delta = e.deltaY < 0 ? 0.12 : -0.12;
    setZoom((z) => Math.max(0.45, Math.min(2.4, Number((z + delta).toFixed(2)))));
  };

  const labelFill = theme === "dark" ? "#D8E1EE" : "#2B374B";
  const edgeBaseStroke =
    theme === "dark" ? "rgba(148, 168, 198, 0.22)" : "rgba(100, 118, 145, 0.24)";

  return (
    <div className="ukb-card ukb-dot-grid relative flex h-full min-h-0 w-full overflow-hidden rounded-[20px]">
      {/* Subtle Top-Left Counter Pill */}
      <div className="ukb-glass absolute left-4 top-4 z-20 flex items-center gap-2 rounded-full border border-[var(--border-subtle)] px-3.5 py-1.5 shadow-[var(--shadow-xs)]">
        <Network className="h-3.5 w-3.5 text-[var(--accent)]" aria-hidden="true" />
        <span className="text-xs font-semibold text-[var(--text-primary)]">知识关系网络</span>
        <Badge tone="neutral">
          {nodes.length} 节点 · {edges.length} 连线
        </Badge>
      </div>

      {/* Full-Bleed Interactive SVG Graph */}
      {nodes.length === 0 ? (
        <div className="flex flex-1 items-center justify-center p-8">
          <EmptyState
            icon={<Network className="h-5 w-5" aria-hidden="true" />}
            title={graphQuery.isLoading ? "正在构建知识图谱..." : "暂无可展示的图谱节点"}
            description="导入并编译文档后，UltraKB 会自动抽取摘要、核心概念与实体间的双链关系网络。"
          />
        </div>
      ) : (
        <svg
          viewBox="0 0 960 640"
          role="img"
          aria-label={`知识图谱可视化，共 ${nodes.length} 个节点与 ${edges.length} 条关联`}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerUp}
          onWheel={handleWheel}
          className="h-full w-full flex-1 cursor-grab select-none active:cursor-grabbing"
        >
          <defs>
            <filter id="ukb-node-glow" x="-40%" y="-40%" width="180%" height="180%">
              <feGaussianBlur stdDeviation="4" result="blur" />
              <feMerge>
                <feMergeNode in="blur" />
                <feMergeNode in="SourceGraphic" />
              </feMerge>
            </filter>
          </defs>

          <g
            transform={`translate(${480 * (1 - zoom) + pan.x * zoom}, ${
              320 * (1 - zoom) + pan.y * zoom
            }) scale(${zoom})`}
          >
            {edges.map((edge, idx) => {
              const src = nodeById.get(edge.source);
              const tgt = nodeById.get(edge.target);
              if (!src || !tgt) return null;
              const hot = Boolean(focusId && (edge.source === focusId || edge.target === focusId));
              return (
                <line
                  key={idx}
                  x1={src.x}
                  y1={src.y}
                  x2={tgt.x}
                  y2={tgt.y}
                  stroke={hot ? "var(--accent)" : edgeBaseStroke}
                  strokeWidth={hot ? 1.75 : 1.05}
                  opacity={focusId && !hot ? 0.14 : hot ? 0.72 : 0.85}
                />
              );
            })}

            {nodes.map((node) => {
              const isSelected = node.id === selectedId;
              const isHovered = node.id === hoveredId;
              const isNeighbor =
                !focusId || node.id === focusId || adjacency.get(focusId)?.has(node.id);
              return (
                <g
                  key={node.id}
                  data-graph-node={node.id}
                  transform={`translate(${node.x}, ${node.y})`}
                  onMouseEnter={() => setHoveredId(node.id)}
                  onMouseLeave={() => setHoveredId(null)}
                  onClick={() => setSelectedId(node.id)}
                  onDoubleClick={() => navigateToWikiPage(node.id)}
                  className="cursor-pointer"
                  opacity={isNeighbor ? 1 : 0.16}
                >
                  <circle
                    r={node.r + (isSelected || isHovered ? 8 : 4)}
                    fill={node.color}
                    fillOpacity={isSelected || isHovered ? 0.2 : 0.1}
                  />
                  <circle
                    r={node.r}
                    fill={node.color}
                    stroke="var(--bg-surface)"
                    strokeWidth={2}
                    filter={isSelected || isHovered ? "url(#ukb-node-glow)" : undefined}
                  />
                  <text
                    y={node.r + 15}
                    textAnchor="middle"
                    fill={labelFill}
                    fontSize={10.5}
                    fontWeight={isSelected || isHovered ? 650 : 500}
                    className="pointer-events-none"
                  >
                    {node.label.length > 22 ? `${node.label.slice(0, 21)}…` : node.label}
                  </text>
                </g>
              );
            })}
          </g>
        </svg>
      )}

      {/* Bottom Floating Frosted-Glass Filter & Zoom Control Island */}
      <div className="ukb-glass absolute bottom-4 left-1/2 z-20 flex max-w-[calc(100%-2rem)] -translate-x-1/2 items-center gap-2 rounded-full border border-[var(--border-subtle)] px-3 py-1.5 shadow-[var(--shadow-float)]">
        <div className="relative shrink-0">
          <Search
            className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--text-muted)]"
            aria-hidden="true"
          />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索节点..."
            aria-label="搜索图谱节点"
            className="h-7 w-32 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] py-1 pl-7.5 pr-2 text-[11px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
          />
        </div>

        {(graphQuery.data?.types ?? []).length > 0 && (
          <div role="group" aria-label="节点类型筛选" className="flex items-center gap-1">
            {graphQuery.data?.types.map((t) => {
              const hidden = hiddenTypes.has(t);
              return (
                <button
                  key={t}
                  type="button"
                  onClick={() => toggleType(t)}
                  aria-pressed={!hidden}
                  className={`inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium transition-opacity ${
                    hidden
                      ? "border-transparent opacity-35"
                      : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-primary)]"
                  }`}
                >
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: SERENE_SPECTRUM_COLORS[t] ?? "#4E6D96" }}
                    aria-hidden="true"
                  />
                  <span>{t}</span>
                </button>
              );
            })}
          </div>
        )}

        <span className="h-4 w-px shrink-0 bg-[var(--border-subtle)]" aria-hidden="true" />

        <div className="inline-flex shrink-0 items-center gap-0.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-0.5">
          <button
            type="button"
            onClick={() => setZoom((z) => Math.max(0.45, Number((z - 0.15).toFixed(2))))}
            aria-label="缩小图谱"
            className="inline-flex h-6.5 w-6.5 cursor-pointer items-center justify-center rounded-full text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
          >
            <ZoomOut className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
          <span className="min-w-10 text-center font-mono text-[10px] text-[var(--text-muted)] tabular-nums">
            {Math.round(zoom * 100)}%
          </span>
          <button
            type="button"
            onClick={() => setZoom((z) => Math.min(2.4, Number((z + 0.15).toFixed(2))))}
            aria-label="放大图谱"
            className="inline-flex h-6.5 w-6.5 cursor-pointer items-center justify-center rounded-full text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
          >
            <ZoomIn className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>

        <button
          type="button"
          onClick={() => {
            setZoom(0.92);
            setPan({ x: 0, y: 0 });
          }}
          aria-label="适应画布"
          title="适应画布"
          className="inline-flex h-7.5 w-7.5 cursor-pointer items-center justify-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
        >
          <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
        </button>

        <button
          type="button"
          onClick={() => {
            setZoom(1);
            setPan({ x: 0, y: 0 });
          }}
          aria-label="重置视图"
          title="重置缩放与位置"
          className="inline-flex h-7.5 w-7.5 cursor-pointer items-center justify-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
        </button>

        <button
          type="button"
          onClick={() => void graphQuery.refetch()}
          aria-label="刷新图谱"
          title="刷新图谱"
          className="inline-flex h-7.5 w-7.5 cursor-pointer items-center justify-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>

      {/* Right Floating Slide-Out Node Card -> Direct to Wiki or Focus Chat */}
      {selectedNode && (
        <aside
          aria-label="节点详情摘要"
          className="ukb-float-island absolute bottom-20 right-4 top-4 z-20 flex w-76 flex-col overflow-hidden rounded-[20px]"
        >
          <div className="flex items-start justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-elevated)]/50 p-4">
            <div className="min-w-0">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--bg-elevated)] px-2.5 py-0.5 text-[10px] font-medium text-[var(--text-secondary)]">
                <span
                  className="h-1.5 w-1.5 rounded-full"
                  style={{ backgroundColor: selectedNode.color }}
                  aria-hidden="true"
                />
                {selectedNode.type}
              </span>
              <h2 className="mt-2 truncate text-sm font-semibold text-[var(--text-primary)]">
                {selectedNode.label}
              </h2>
              <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                {selectedNode.id}
              </div>
            </div>
            <button
              type="button"
              onClick={() => setSelectedId(null)}
              aria-label="关闭节点详情"
              className="inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-xl text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          <div className="flex-1 space-y-4 overflow-y-auto p-4 text-xs">
            {selectedNode.description && (
              <p className="leading-relaxed text-[var(--text-secondary)]">
                {selectedNode.description}
              </p>
            )}

            <div className="grid grid-cols-2 gap-2.5">
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/55 px-3 py-2.5">
                <div className="text-[10px] text-[var(--text-muted)]">入链引用</div>
                <div className="mt-0.5 font-mono text-base font-bold text-[var(--text-primary)] tabular-nums">
                  {selectedNode.in}
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/55 px-3 py-2.5">
                <div className="text-[10px] text-[var(--text-muted)]">出链指向</div>
                <div className="mt-0.5 font-mono text-base font-bold text-[var(--text-primary)] tabular-nums">
                  {selectedNode.out}
                </div>
              </div>
            </div>

            {selectedNode.sources.length > 0 && (
              <div>
                <div className="mb-1.5 text-[11px] font-semibold text-[var(--text-muted)]">
                  关联来源 ({selectedNode.sources.length})
                </div>
                <ul className="space-y-1 font-mono text-[11px] text-[var(--text-secondary)]">
                  {selectedNode.sources.map((s) => (
                    <li
                      key={s}
                      className="truncate rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/50 px-2.5 py-1.5"
                    >
                      {s}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          <div className="grid grid-cols-2 gap-2 border-t border-[var(--border-subtle)] p-3">
            <Button
              variant="subtle"
              size="xs"
              icon={<MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />}
              onClick={() =>
                focusContextInChat(
                  { id: selectedNode.id, label: selectedNode.label, kind: "wiki" },
                  `请详细解释「${selectedNode.label}」的核心含义及其在知识库中的关联脉络。`,
                )
              }
            >
              聚焦提问
            </Button>
            <Button
              variant="primary"
              size="xs"
              icon={<ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />}
              onClick={() => navigateToWikiPage(selectedNode.id)}
            >
              直达 Wiki
            </Button>
          </div>
        </aside>
      )}
    </div>
  );
};
