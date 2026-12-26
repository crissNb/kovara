import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, Maximize2, RefreshCw, X } from "lucide-react";
import { api } from "../api";
import type { GraphData, GraphEdge, GraphNode, Scope } from "../types";

interface GraphViewProps {
  theme: "light" | "dark";
  onOpenDoc: (path: string) => void;
}

interface SimNode extends GraphNode {
  x: number;
  y: number;
  vx: number;
  vy: number;
  radius: number;
}

function getColors(theme: "light" | "dark") {
  if (theme === "dark") {
    return {
      text: "#ECE8DF",
      textMuted: "#9A9387",
      dirFill: "#211F1B",
      dirStroke: "#5A5348",
      docGlobal: "#D46B49",
      docProject: "#7AA7CF",
      reviewRing: "#DB6B64",
      edgeHier: "rgba(180, 173, 161, 0.22)",
      edgeRel: "rgba(212, 198, 176, 0.45)",
      edgeDepends: "#7AA7CF",
      edgeSupersedes: "#D8A552",
      edgeContradicts: "#DB6B64",
      highlight: "#E27E5D",
    };
  }
  return {
    text: "#1B1917",
    textMuted: "#6F685E",
    dirFill: "#FCFBF8",
    dirStroke: "#B8B0A0",
    docGlobal: "#A64427",
    docProject: "#2E4E6E",
    reviewRing: "#A6342E",
    edgeHier: "rgba(110, 102, 90, 0.24)",
    edgeRel: "rgba(70, 64, 56, 0.36)",
    edgeDepends: "#2E4E6E",
    edgeSupersedes: "#9A6518",
    edgeContradicts: "#A6342E",
    highlight: "#A64427",
  };
}

export function GraphView({ theme, onOpenDoc }: GraphViewProps) {
  const [flatten, setFlatten] = useState(true);
  const [showHierarchy, setShowHierarchy] = useState(true);
  const [showRelations, setShowRelations] = useState(true);
  const [scope, setScope] = useState<Scope | "">("");
  const [directory, setDirectory] = useState("");
  const [graph, setGraph] = useState<GraphData>({ nodes: [], edges: [] });
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null);
  const [layoutSeed, setLayoutSeed] = useState(0);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const nodesRef = useRef<SimNode[]>([]);
  const edgesRef = useRef<GraphEdge[]>([]);
  const hoveredRef = useRef<string | null>(null);
  const selectedIdRef = useRef<string | null>(null);
  const draggingRef = useRef<SimNode | null>(null);
  const panningRef = useRef<{ startX: number; startY: number; origX: number; origY: number } | null>(
    null
  );
  const cameraRef = useRef({ x: 0, y: 0, zoom: 1 });
  const movedDuringPointerRef = useRef(false);

  useEffect(() => {
    selectedIdRef.current = selectedNode?.id ?? null;
  }, [selectedNode]);

  const loadGraph = useCallback(async () => {
    const data = await api.getGraph({
      flatten,
      hierarchy: showHierarchy,
      relations: showRelations,
      scope,
      directory,
    });
    setGraph(data);
    setSelectedNode((prev) =>
      prev ? data.nodes.find((n) => n.id === prev.id) ?? null : null
    );
  }, [flatten, showHierarchy, showRelations, scope, directory]);

  useEffect(() => {
    void loadGraph();
  }, [loadGraph]);

  const directories = useMemo(() => {
    const set = new Set<string>();
    for (const n of graph.nodes) {
      if (n.kind === "doc" && n.directory) {
        const top = n.directory.split("/")[0];
        if (top) set.add(top);
        set.add(n.directory);
      }
    }
    return Array.from(set).sort();
  }, [graph.nodes]);

  const fitView = useCallback(() => {
    const canvas = canvasRef.current;
    const nodes = nodesRef.current;
    if (!canvas || nodes.length === 0) {
      cameraRef.current = { x: 0, y: 0, zoom: 1 };
      return;
    }
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const n of nodes) {
      if (n.x < minX) minX = n.x;
      if (n.x > maxX) maxX = n.x;
      if (n.y < minY) minY = n.y;
      if (n.y > maxY) maxY = n.y;
    }
    const w = canvas.clientWidth || 800;
    const h = canvas.clientHeight || 600;
    const spanX = Math.max(160, maxX - minX + 160);
    const spanY = Math.max(160, maxY - minY + 160);
    const zoom = Math.max(0.35, Math.min(1.5, Math.min(w / spanX, h / spanY)));
    cameraRef.current = {
      x: -(minX + maxX) / 2,
      y: -(minY + maxY) / 2,
      zoom,
    };
  }, []);

  // Build simulation nodes whenever graph changes
  useEffect(() => {
    const prevPos = new Map(nodesRef.current.map((n) => [n.id, { x: n.x, y: n.y }]));
    const count = Math.max(1, graph.nodes.length);
    const spread = Math.min(340, 70 + count * 14);

    nodesRef.current = graph.nodes.map((node, i) => {
      const existing = layoutSeed === 0 ? prevPos.get(node.id) : undefined;
      const angle = (i / count) * Math.PI * 2;
      const r = spread * (0.45 + 0.55 * ((i * 37) % 11) / 11);
      const net = node.votes ? Math.max(0, node.votes.up - node.votes.down) : 0;
      const radius =
        node.kind === "directory"
          ? 11
          : Math.min(14, 6.5 + Math.sqrt(node.degree + net) * 1.6);

      return {
        ...node,
        x: existing ? existing.x : Math.cos(angle) * r,
        y: existing ? existing.y : Math.sin(angle) * r,
        vx: 0,
        vy: 0,
        radius,
      };
    });
    edgesRef.current = graph.edges;
    cameraRef.current = { x: 0, y: 0, zoom: 1 };
  }, [graph, layoutSeed]);

  // Force-directed animation & crisp HiDPI canvas renderer
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let rafId = 0;
    let alpha = 1.0;

    const colors = getColors(theme);

    const stepPhysics = () => {
      const nodes = nodesRef.current;
      const edges = edgesRef.current;
      if (nodes.length === 0) return;

      const byId = new Map(nodes.map((n) => [n.id, n]));
      const repulsion = 3600;
      const springLen = 105;
      const springK = 0.025;
      const gravity = 0.012;

      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        // Center gravity
        a.vx -= a.x * gravity * alpha;
        a.vy -= a.y * gravity * alpha;

        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j];
          const dx = b.x - a.x || 0.01;
          const dy = b.y - a.y || 0.01;
          const distSq = Math.max(220, dx * dx + dy * dy);
          const dist = Math.sqrt(distSq);
          const force = (repulsion / distSq) * alpha;
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          a.vx -= fx;
          a.vy -= fy;
          b.vx += fx;
          b.vy += fy;
        }
      }

      for (const e of edges) {
        const a = byId.get(e.source);
        const b = byId.get(e.target);
        if (!a || !b) continue;
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.max(1, Math.sqrt(dx * dx + dy * dy));
        const desired = e.kind === "hierarchy" ? 82 : springLen;
        const diff = dist - desired;
        const f = diff * springK * alpha;
        const fx = (dx / dist) * f;
        const fy = (dy / dist) * f;
        a.vx += fx;
        a.vy += fy;
        b.vx -= fx;
        b.vy -= fy;
      }

      for (const n of nodes) {
        if (draggingRef.current?.id === n.id) {
          n.vx = 0;
          n.vy = 0;
          continue;
        }
        n.vx *= 0.84;
        n.vy *= 0.84;
        n.x += n.vx;
        n.y += n.vy;
      }

      alpha = Math.max(0.02, alpha * 0.992);
    };

    const draw = () => {
      const dpr = window.devicePixelRatio || 1;
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
        canvas.width = Math.floor(w * dpr);
        canvas.height = Math.floor(h * dpr);
      }

      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, w, h);

      const cam = cameraRef.current;
      ctx.translate(w / 2 + cam.x * cam.zoom, h / 2 + cam.y * cam.zoom);
      ctx.scale(cam.zoom, cam.zoom);

      const nodes = nodesRef.current;
      const edges = edgesRef.current;
      const byId = new Map(nodes.map((n) => [n.id, n]));
      const activeId = hoveredRef.current || selectedIdRef.current;

      const neighbors = new Set<string>();
      if (activeId) {
        neighbors.add(activeId);
        for (const e of edges) {
          if (e.source === activeId) neighbors.add(e.target);
          if (e.target === activeId) neighbors.add(e.source);
        }
      }

      // Draw edges
      for (const e of edges) {
        const a = byId.get(e.source);
        const b = byId.get(e.target);
        if (!a || !b) continue;

        const isConnected =
          !activeId || e.source === activeId || e.target === activeId;

        ctx.save();
        ctx.globalAlpha = isConnected ? 1 : 0.14;
        ctx.beginPath();
        if (e.kind === "hierarchy") {
          ctx.setLineDash([4, 4]);
          ctx.strokeStyle = colors.edgeHier;
          ctx.lineWidth = 1.1;
        } else {
          ctx.setLineDash([]);
          ctx.lineWidth = isConnected && activeId ? 1.8 : 1.25;
          if (e.type === "contradicts") ctx.strokeStyle = colors.edgeContradicts;
          else if (e.type === "supersedes") ctx.strokeStyle = colors.edgeSupersedes;
          else if (e.type === "depends_on") ctx.strokeStyle = colors.edgeDepends;
          else ctx.strokeStyle = colors.edgeRel;
        }
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();

        // Directional arrowhead for semantic relation edges
        if (e.kind === "relation") {
          const angle = Math.atan2(b.y - a.y, b.x - a.x);
          const tipX = b.x - Math.cos(angle) * (b.radius + 4);
          const tipY = b.y - Math.sin(angle) * (b.radius + 4);
          ctx.setLineDash([]);
          ctx.fillStyle = ctx.strokeStyle;
          ctx.beginPath();
          ctx.moveTo(tipX, tipY);
          ctx.lineTo(
            tipX - Math.cos(angle - 0.36) * 6,
            tipY - Math.sin(angle - 0.36) * 6
          );
          ctx.lineTo(
            tipX - Math.cos(angle + 0.36) * 6,
            tipY - Math.sin(angle + 0.36) * 6
          );
          ctx.closePath();
          ctx.fill();
        }
        ctx.restore();
      }

      // Draw nodes
      for (const n of nodes) {
        const dimmed = activeId !== null && !neighbors.has(n.id);
        const isFocus = n.id === activeId;

        ctx.save();
        ctx.globalAlpha = dimmed ? 0.2 : 1;

        if (n.kind === "directory") {
          const size = 16;
          ctx.fillStyle = colors.dirFill;
          ctx.strokeStyle = isFocus ? colors.highlight : colors.dirStroke;
          ctx.lineWidth = isFocus ? 2 : 1.25;
          ctx.beginPath();
          ctx.roundRect(n.x - size / 2, n.y - size / 2, size, size, 3);
          ctx.fill();
          ctx.stroke();
        } else {
          ctx.beginPath();
          ctx.arc(n.x, n.y, n.radius, 0, Math.PI * 2);
          ctx.fillStyle =
            n.scope === "project" ? colors.docProject : colors.docGlobal;
          ctx.fill();

          if (n.needs_review) {
            ctx.beginPath();
            ctx.arc(n.x, n.y, n.radius + 3, 0, Math.PI * 2);
            ctx.strokeStyle = colors.reviewRing;
            ctx.lineWidth = 1.5;
            ctx.stroke();
          } else if (isFocus) {
            ctx.beginPath();
            ctx.arc(n.x, n.y, n.radius + 3.5, 0, Math.PI * 2);
            ctx.strokeStyle = colors.highlight;
            ctx.lineWidth = 1.5;
            ctx.stroke();
          }
        }

        // Crisp label
        ctx.font =
          n.kind === "directory"
            ? '500 10.5px "IBM Plex Mono", monospace'
            : `${isFocus ? "600" : "400"} 11.5px "Instrument Sans", sans-serif`;
        ctx.fillStyle = isFocus ? colors.text : colors.textMuted;
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        const label =
          n.label.length > 28 ? `${n.label.slice(0, 26)}…` : n.label;
        ctx.fillText(label, n.x, n.y + n.radius + 5);
        ctx.restore();
      }

      ctx.restore();
    };

    const tick = () => {
      if (alpha > 0.025 || draggingRef.current) {
        stepPhysics();
      }
      draw();
      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [theme, graph, layoutSeed]);

  const screenToWorld = (clientX: number, clientY: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    const cam = cameraRef.current;
    const sx = clientX - rect.left;
    const sy = clientY - rect.top;
    return {
      x: (sx - rect.width / 2) / cam.zoom - cam.x,
      y: (sy - rect.height / 2) / cam.zoom - cam.y,
    };
  };

  const hitTest = (wx: number, wy: number): SimNode | null => {
    const nodes = nodesRef.current;
    for (let i = nodes.length - 1; i >= 0; i--) {
      const n = nodes[i];
      const dx = wx - n.x;
      const dy = wy - n.y;
      const hitR = n.radius + 7;
      if (dx * dx + dy * dy <= hitR * hitR) return n;
    }
    return null;
  };

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    movedDuringPointerRef.current = false;
    const world = screenToWorld(e.clientX, e.clientY);
    const hit = hitTest(world.x, world.y);
    if (hit) {
      draggingRef.current = hit;
    } else {
      panningRef.current = {
        startX: e.clientX,
        startY: e.clientY,
        origX: cameraRef.current.x,
        origY: cameraRef.current.y,
      };
    }
  };

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const world = screenToWorld(e.clientX, e.clientY);
    if (draggingRef.current) {
      movedDuringPointerRef.current = true;
      draggingRef.current.x = world.x;
      draggingRef.current.y = world.y;
      return;
    }
    if (panningRef.current) {
      movedDuringPointerRef.current = true;
      const dx = (e.clientX - panningRef.current.startX) / cameraRef.current.zoom;
      const dy = (e.clientY - panningRef.current.startY) / cameraRef.current.zoom;
      cameraRef.current.x = panningRef.current.origX + dx;
      cameraRef.current.y = panningRef.current.origY + dy;
      return;
    }
    const hit = hitTest(world.x, world.y);
    hoveredRef.current = hit?.id ?? null;
  };

  const onPointerUp = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const wasMoved = movedDuringPointerRef.current;
    draggingRef.current = null;
    panningRef.current = null;
    if (!wasMoved) {
      const world = screenToWorld(e.clientX, e.clientY);
      const hit = hitTest(world.x, world.y);
      setSelectedNode(hit ?? null);
    }
  };

  const onDoubleClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const world = screenToWorld(e.clientX, e.clientY);
    const hit = hitTest(world.x, world.y);
    if (hit && hit.kind === "doc") {
      onOpenDoc(hit.path);
    }
  };

  const onWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.1 : 0.91;
    cameraRef.current.zoom = Math.max(
      0.3,
      Math.min(3.0, cameraRef.current.zoom * factor)
    );
  };

  const selectedEdges = useMemo(() => {
    if (!selectedNode) return [];
    return graph.edges.filter(
      (e) => e.source === selectedNode.id || e.target === selectedNode.id
    );
  }, [graph.edges, selectedNode]);

  return (
    <div className="graph-shell">
      <canvas
        ref={canvasRef}
        className="graph-canvas"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onDoubleClick={onDoubleClick}
        onWheel={onWheel}
      />

      <div className="graph-controls">
        <label className="graph-toggle">
          <input
            type="checkbox"
            checked={flatten}
            onChange={(e) => setFlatten(e.target.checked)}
          />
          Flatten hierarchy
        </label>

        {!flatten && (
          <label className="graph-toggle">
            <input
              type="checkbox"
              checked={showHierarchy}
              onChange={(e) => setShowHierarchy(e.target.checked)}
            />
            Directory edges
          </label>
        )}

        <label className="graph-toggle">
          <input
            type="checkbox"
            checked={showRelations}
            onChange={(e) => setShowRelations(e.target.checked)}
          />
          Relations
        </label>

        <select
          className="graph-select"
          value={scope}
          onChange={(e) => setScope(e.target.value as Scope | "")}
        >
          <option value="">All scopes</option>
          <option value="global">Global only</option>
          <option value="project">Project only</option>
        </select>

        {directories.length > 0 && (
          <select
            className="graph-select"
            value={directory}
            onChange={(e) => setDirectory(e.target.value)}
          >
            <option value="">All directories</option>
            {directories.map((d) => (
              <option key={d} value={d}>
                {d}/
              </option>
            ))}
          </select>
        )}

        <button type="button" className="btn btn-icon" title="Fit graph to view" onClick={fitView}>
          <Maximize2 size={13} />
        </button>
        <button
          type="button"
          className="btn btn-icon"
          title="Re-run layout"
          onClick={() => setLayoutSeed((s) => s + 1)}
        >
          <RefreshCw size={13} />
        </button>
      </div>

      <div className="graph-legend">
        <span className="legend-item">
          <span
            className="pip"
            style={{ background: "var(--accent)", width: 8, height: 8 }}
          />
          global
        </span>
        <span className="legend-item">
          <span
            className="pip"
            style={{ background: "var(--scope-project)", width: 8, height: 8 }}
          />
          project
        </span>
        {!flatten && (
          <span className="legend-item">
            <span
              style={{
                width: 9,
                height: 9,
                border: "1.5px solid var(--border-strong)",
                borderRadius: 2,
                display: "inline-block",
              }}
            />
            directory
          </span>
        )}
        <span className="legend-item">
          {graph.nodes.filter((n) => n.kind === "doc").length} notes ·{" "}
          {graph.edges.filter((e) => e.kind === "relation").length} links
        </span>
      </div>

      {graph.nodes.length === 0 && (
        <div
          style={{
            position: "absolute",
            inset: 0,
            pointerEvents: "none",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <div className="empty-state">
            <h2>No graph nodes yet</h2>
            <p>Add knowledge notes and link them via relations or [[wikilinks]] to see your graph take shape.</p>
          </div>
        </div>
      )}

      {selectedNode && (
        <div className="graph-card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span className="badge">{selectedNode.kind}</span>
            <button
              type="button"
              className="btn btn-ghost btn-icon"
              onClick={() => setSelectedNode(null)}
            >
              <X size={13} />
            </button>
          </div>
          <h3>{selectedNode.label}</h3>
          <div className="inspector-link-sub" style={{ marginBottom: 8 }}>
            {selectedNode.path}
          </div>
          {selectedNode.summary && (
            <p style={{ margin: "0 0 10px", fontSize: 13, color: "var(--ink-secondary)" }}>
              {selectedNode.summary}
            </p>
          )}
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 12 }}>
            {selectedNode.scope && (
              <span
                className={`badge ${
                  selectedNode.scope === "project" ? "badge-project" : "badge-global"
                }`}
              >
                {selectedNode.scope}
              </span>
            )}
            {selectedNode.votes && (
              <span className="badge">
                +{selectedNode.votes.up}/-{selectedNode.votes.down}
              </span>
            )}
            {selectedNode.origin_repo && (
              <span className="badge">{selectedNode.origin_repo}</span>
            )}
          </div>

          {selectedEdges.length > 0 && (
            <div style={{ marginBottom: 12 }}>
              <div className="inspector-heading" style={{ marginBottom: 6 }}>
                Connections ({selectedEdges.length})
              </div>
              <div className="inspector-list">
                {selectedEdges.slice(0, 8).map((e, idx) => {
                  const other = e.source === selectedNode.id ? e.target : e.source;
                  const dir = e.source === selectedNode.id ? "→" : "←";
                  return (
                    <div key={`${e.source}-${e.target}-${idx}`} className="inspector-link-row">
                      <span className="inspector-link-sub" style={{ flex: 1 }}>
                        {dir} {other.replace(/^dir:/, "")}
                      </span>
                      <span className={`rel-tag ${e.type}`}>{e.type}</span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {selectedNode.kind === "doc" && (
            <button
              type="button"
              className="btn btn-primary"
              style={{ width: "100%", justifyContent: "center" }}
              onClick={() => onOpenDoc(selectedNode.path)}
            >
              Open note <ArrowUpRight size={13} />
            </button>
          )}
        </div>
      )}
    </div>
  );
}
