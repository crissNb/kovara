import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { GraphData, GraphEdge, GraphNode, GraphOptions, Scope } from "../types";

interface GraphViewProps {
  theme: "light" | "dark";
  revision: number; // changes when the vault did
  load: (options: GraphOptions) => Promise<GraphData>;
  onOpenDoc: (path: string) => void;
}

interface SimNode extends GraphNode {
  x: number;
  y: number;
  vx: number;
  vy: number;
  radius: number;
  clusterKey: string;
}

interface Pt {
  x: number;
  y: number;
}

function getPalette(theme: "light" | "dark") {
  if (theme === "dark") {
    return {
      sheet: "#13161B",
      gridMinor: "rgba(236, 239, 243, 0.032)",
      gridMajor: "rgba(236, 239, 243, 0.075)",
      gridCross: "rgba(236, 239, 243, 0.16)",
      text: "#ECEFF3",
      textMuted: "#9BA5B2",
      dirFill: "#13161B",
      dirStroke: "#525D6B",
      docGlobal: "#6096FF",
      docProject: "#3EC4AE",
      reviewRing: "#F05D54",
      edgeHier: "rgba(164, 174, 186, 0.24)",
      edgeRel: "rgba(164, 174, 186, 0.42)",
      edgeDepends: "#6096FF",
      edgeSupersedes: "#E5A43B",
      edgeContradicts: "#F05D54",
      hullFill: "rgba(96, 150, 255, 0.04)",
      hullStroke: "rgba(164, 174, 186, 0.24)",
      hullStrokeActive: "rgba(96, 150, 255, 0.58)",
      highlight: "#6096FF",
    };
  }
  return {
    sheet: "#FAFBFA",
    gridMinor: "rgba(17, 19, 21, 0.038)",
    gridMajor: "rgba(17, 19, 21, 0.085)",
    gridCross: "rgba(17, 19, 21, 0.18)",
    text: "#111315",
    textMuted: "#555D66",
    dirFill: "#FAFBFA",
    dirStroke: "#8F97A0",
    docGlobal: "#1144AA",
    docProject: "#0D6E5E",
    reviewRing: "#C8281E",
    edgeHier: "rgba(85, 93, 102, 0.26)",
    edgeRel: "rgba(66, 72, 79, 0.36)",
    edgeDepends: "#1144AA",
    edgeSupersedes: "#9F5B00",
    edgeContradicts: "#C8281E",
    hullFill: "rgba(17, 68, 170, 0.032)",
    hullStroke: "rgba(105, 112, 120, 0.28)",
    hullStrokeActive: "rgba(17, 68, 170, 0.55)",
    highlight: "#1144AA",
  };
}

function convexHull(points: Pt[]): Pt[] {
  if (points.length <= 2) return points;
  const pts = [...points].sort((a, b) => (a.x === b.x ? a.y - b.y : a.x - b.x));
  const cross = (o: Pt, a: Pt, b: Pt) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const lower: Pt[] = [];
  for (const p of pts) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) {
      lower.pop();
    }
    lower.push(p);
  }
  const upper: Pt[] = [];
  for (let i = pts.length - 1; i >= 0; i--) {
    const p = pts[i];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) {
      upper.pop();
    }
    upper.push(p);
  }
  lower.pop();
  upper.pop();
  return [...lower, ...upper];
}

function drawPaddedHull(ctx: CanvasRenderingContext2D, pts: Pt[], pad: number) {
  if (pts.length === 0) return;
  if (pts.length === 1) {
    ctx.beginPath();
    ctx.arc(pts[0].x, pts[0].y, pad, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    return;
  }
  if (pts.length === 2) {
    const [a, b] = pts;
    const angle = Math.atan2(b.y - a.y, b.x - a.x);
    ctx.beginPath();
    ctx.arc(a.x, a.y, pad, angle + Math.PI / 2, angle + (Math.PI * 3) / 2);
    ctx.arc(b.x, b.y, pad, angle - Math.PI / 2, angle + Math.PI / 2);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    return;
  }

  const hull = convexHull(pts);
  const cx = hull.reduce((s, p) => s + p.x, 0) / hull.length;
  const cy = hull.reduce((s, p) => s + p.y, 0) / hull.length;
  const expanded = hull.map((p) => {
    const dx = p.x - cx;
    const dy = p.y - cy;
    const d = Math.max(1, Math.hypot(dx, dy));
    return { x: p.x + (dx / d) * pad, y: p.y + (dy / d) * pad };
  });

  ctx.beginPath();
  const n = expanded.length;
  const lastMid = {
    x: (expanded[n - 1].x + expanded[0].x) / 2,
    y: (expanded[n - 1].y + expanded[0].y) / 2,
  };
  ctx.moveTo(lastMid.x, lastMid.y);
  for (let i = 0; i < n; i++) {
    const cur = expanded[i];
    const next = expanded[(i + 1) % n];
    const mid = { x: (cur.x + next.x) / 2, y: (cur.y + next.y) / 2 };
    ctx.quadraticCurveTo(cur.x, cur.y, mid.x, mid.y);
  }
  ctx.closePath();
  ctx.fill();
  ctx.stroke();
}

export function GraphView({ theme, revision, load, onOpenDoc }: GraphViewProps) {
  const [flatten, setFlatten] = useState(true);
  const [showHulls, setShowHulls] = useState(true);
  const [showRelations, setShowRelations] = useState(true);
  const [scope, setScope] = useState<Scope | "">("");
  const [directory, setDirectory] = useState("");
  const [nodeSearch, setNodeSearch] = useState("");
  const [graph, setGraph] = useState<GraphData>({ nodes: [], edges: [] });
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null);
  const [layoutSeed, setLayoutSeed] = useState(0);
  const [zoomPct, setZoomPct] = useState(100);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const nodesRef = useRef<SimNode[]>([]);
  const edgesRef = useRef<GraphEdge[]>([]);
  const hoveredRef = useRef<string | null>(null);
  const selectedIdRef = useRef<string | null>(null);
  const searchQueryRef = useRef("");
  const draggingRef = useRef<SimNode | null>(null);
  const panningRef = useRef<{
    startX: number;
    startY: number;
    origX: number;
    origY: number;
  } | null>(null);
  const cameraRef = useRef({ x: 0, y: 0, zoom: 1 });
  const movedDuringPointerRef = useRef(false);
  // Draws again, and lets the nodes move if given some energy; nothing runs while all is still
  const wakeRef = useRef<(energy?: number) => void>(() => {});
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    selectedIdRef.current = selectedNode?.id ?? null;
    wakeRef.current();
  }, [selectedNode]);

  const findNode = (query: string) =>
    nodesRef.current.find(
      (n) => n.label.toLowerCase().includes(query) || n.path.toLowerCase().includes(query)
    );

  useEffect(() => {
    searchQueryRef.current = nodeSearch.trim().toLowerCase();
    wakeRef.current();
    const hit = searchQueryRef.current && findNode(searchQueryRef.current);
    if (hit) {
      cameraRef.current.x = -hit.x;
      cameraRef.current.y = -hit.y;
    }
  }, [nodeSearch]);

  useEffect(() => {
    let current = true;
    load({ flatten, hierarchy: !flatten, relations: showRelations, scope, directory })
      .then((data) => {
        if (!current) return;
        setError(null);
        // The same graph again would only shake the nodes
        setGraph((prev) => (JSON.stringify(prev) === JSON.stringify(data) ? prev : data));
        setSelectedNode((prev) =>
          prev ? data.nodes.find((n) => n.id === prev.id) ?? null : null
        );
      })
      .catch((err: Error) => current && setError(err.message));
    return () => {
      current = false;
    };
  }, [load, flatten, showRelations, scope, directory, revision]);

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
      setZoomPct(100);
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
    const spanX = Math.max(200, maxX - minX + 180);
    const spanY = Math.max(200, maxY - minY + 180);
    const zoom = Math.max(0.35, Math.min(1.4, Math.min(w / spanX, h / spanY)));
    cameraRef.current = {
      x: -(minX + maxX) / 2,
      y: -(minY + maxY) / 2,
      zoom,
    };
    setZoomPct(Math.round(zoom * 100));
    wakeRef.current();
  }, []);

  // Build simulation nodes preserving positions smoothly across mode toggles
  useEffect(() => {
    const prevPos = new Map(nodesRef.current.map((n) => [n.id, { x: n.x, y: n.y }]));
    const clusterKeys = Array.from(
      new Set(
        graph.nodes.map((n) => {
          const base = n.kind === "directory" ? n.path : n.directory;
          return base ? base.split("/")[0] : "(root)";
        })
      )
    ).sort();

    const clusterAnchor = new Map<string, Pt>();
    const ringR = Math.min(240, 95 + clusterKeys.length * 24);
    clusterKeys.forEach((key, idx) => {
      const a = (idx / Math.max(1, clusterKeys.length)) * Math.PI * 2 - Math.PI / 2;
      clusterAnchor.set(key, { x: Math.cos(a) * ringR, y: Math.sin(a) * ringR });
    });

    nodesRef.current = graph.nodes.map((node, i) => {
      const base = node.kind === "directory" ? node.path : node.directory;
      const clusterKey = base ? base.split("/")[0] : "(root)";
      const anchor = clusterAnchor.get(clusterKey) ?? { x: 0, y: 0 };
      const existing = layoutSeed === 0 ? prevPos.get(node.id) : undefined;
      const jitterAngle = (i * 2.39996) % (Math.PI * 2);
      const jitterR = 26 + (i % 5) * 14;
      const net = node.votes ? Math.max(0, node.votes.up - node.votes.down) : 0;
      const radius =
        node.kind === "directory"
          ? 9
          : Math.min(11.5, 6 + Math.sqrt(node.degree + net) * 1.4);

      return {
        ...node,
        x: existing ? existing.x : anchor.x + Math.cos(jitterAngle) * jitterR,
        y: existing ? existing.y : anchor.y + Math.sin(jitterAngle) * jitterR,
        vx: 0,
        vy: 0,
        radius,
        clusterKey,
      };
    });
    edgesRef.current = graph.edges;
  }, [graph, layoutSeed]);

  // Physics + World-Space Architectural Grid + Directory Hulls + Curved Arcs + Label Culling
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let rafId = 0;
    let running = false;
    let alpha = 0;
    const colors = getPalette(theme);

    const clusterKeys = Array.from(new Set(nodesRef.current.map((n) => n.clusterKey))).sort();
    const clusterAnchors = new Map<string, Pt>();
    const ringR = Math.min(240, 100 + clusterKeys.length * 24);
    clusterKeys.forEach((k, idx) => {
      const a = (idx / Math.max(1, clusterKeys.length)) * Math.PI * 2 - Math.PI / 2;
      clusterAnchors.set(k, { x: Math.cos(a) * ringR, y: Math.sin(a) * ringR });
    });

    const stepPhysics = () => {
      const nodes = nodesRef.current;
      const edges = edgesRef.current;
      if (nodes.length === 0) return;

      const byId = new Map(nodes.map((n) => [n.id, n]));
      const repulsion = 5200;
      const springLen = 135;
      const springK = 0.02;
      const clusterK = 0.015;
      const gravity = 0.006;

      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        a.vx -= a.x * gravity * alpha;
        a.vy -= a.y * gravity * alpha;

        // Soft directory neighborhood pull keeps clusters spatially legible
        const anchor = clusterAnchors.get(a.clusterKey);
        if (anchor && clusterKeys.length > 1) {
          a.vx += (anchor.x - a.x) * clusterK * alpha;
          a.vy += (anchor.y - a.y) * clusterK * alpha;
        }

        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j];
          const dx = b.x - a.x || 0.01;
          const dy = b.y - a.y || 0.01;
          const distSq = Math.max(260, dx * dx + dy * dy);
          const dist = Math.sqrt(distSq);
          const sameCluster = a.clusterKey === b.clusterKey;
          const rep = sameCluster ? repulsion * 0.72 : repulsion * 1.15;
          const force = (rep / distSq) * alpha;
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
        const dist = Math.max(1, Math.hypot(dx, dy));
        const desired = e.kind === "hierarchy" ? 96 : springLen;
        const f = (dist - desired) * springK * alpha;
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
        n.vx *= 0.82;
        n.vy *= 0.82;
        n.x += n.vx;
        n.y += n.vy;
      }

      alpha = Math.max(0.015, alpha * 0.99);
    };

    const drawWorldGrid = (w: number, h: number) => {
      const cam = cameraRef.current;
      const minor = 40;
      const major = 200;
      const left = -w / (2 * cam.zoom) - cam.x;
      const right = w / (2 * cam.zoom) - cam.x;
      const top = -h / (2 * cam.zoom) - cam.y;
      const bottom = h / (2 * cam.zoom) - cam.y;

      if (cam.zoom >= 0.45) {
        ctx.beginPath();
        ctx.strokeStyle = colors.gridMinor;
        ctx.lineWidth = 1 / cam.zoom;
        const sx = Math.floor(left / minor) * minor;
        for (let x = sx; x <= right; x += minor) {
          ctx.moveTo(x, top);
          ctx.lineTo(x, bottom);
        }
        const sy = Math.floor(top / minor) * minor;
        for (let y = sy; y <= bottom; y += minor) {
          ctx.moveTo(left, y);
          ctx.lineTo(right, y);
        }
        ctx.stroke();
      }

      ctx.beginPath();
      ctx.strokeStyle = colors.gridMajor;
      ctx.lineWidth = 1 / cam.zoom;
      const mx = Math.floor(left / major) * major;
      for (let x = mx; x <= right; x += major) {
        ctx.moveTo(x, top);
        ctx.lineTo(x, bottom);
      }
      const my = Math.floor(top / major) * major;
      for (let y = my; y <= bottom; y += major) {
        ctx.moveTo(left, y);
        ctx.lineTo(right, y);
      }
      ctx.stroke();

      // Subtle architectural + registration marks at major intersections
      ctx.beginPath();
      ctx.strokeStyle = colors.gridCross;
      ctx.lineWidth = 1 / cam.zoom;
      const arm = 4 / cam.zoom;
      for (let x = mx; x <= right; x += major) {
        for (let y = my; y <= bottom; y += major) {
          ctx.moveTo(x - arm, y);
          ctx.lineTo(x + arm, y);
          ctx.moveTo(x, y - arm);
          ctx.lineTo(x, y + arm);
        }
      }
      ctx.stroke();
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
      ctx.fillStyle = colors.sheet;
      ctx.fillRect(0, 0, w, h);

      const cam = cameraRef.current;
      ctx.translate(w / 2 + cam.x * cam.zoom, h / 2 + cam.y * cam.zoom);
      ctx.scale(cam.zoom, cam.zoom);

      drawWorldGrid(w, h);

      const nodes = nodesRef.current;
      const edges = edgesRef.current;
      const byId = new Map(nodes.map((n) => [n.id, n]));
      const activeId = hoveredRef.current || selectedIdRef.current;
      const searchQ = searchQueryRef.current;

      const neighbors = new Set<string>();
      if (activeId) {
        neighbors.add(activeId);
        for (const e of edges) {
          if (e.source === activeId) neighbors.add(e.target);
          if (e.target === activeId) neighbors.add(e.source);
        }
      }

      // 1. Directory convex hulls (rendered behind edges & nodes)
      if (showHulls) {
        const groups = new Map<string, SimNode[]>();
        for (const n of nodes) {
          if (n.kind !== "doc" || !n.directory) continue;
          const list = groups.get(n.clusterKey) ?? [];
          list.push(n);
          groups.set(n.clusterKey, list);
        }
        const activeCluster = activeId ? byId.get(activeId)?.clusterKey : null;
        for (const [key, members] of groups.entries()) {
          if (members.length === 0) continue;
          const isActiveCluster = activeCluster === key;
          ctx.save();
          ctx.globalAlpha = activeCluster && !isActiveCluster ? 0.25 : 1;
          ctx.fillStyle = colors.hullFill;
          ctx.strokeStyle = isActiveCluster ? colors.hullStrokeActive : colors.hullStroke;
          ctx.lineWidth = 1 / cam.zoom;
          ctx.setLineDash([4 / cam.zoom, 4 / cam.zoom]);
          drawPaddedHull(
            ctx,
            members.map((m) => ({ x: m.x, y: m.y })),
            34
          );
          ctx.setLineDash([]);

          // Pin directory neighborhood header at topmost vertex
          let topNode = members[0];
          for (const m of members) {
            if (m.y < topNode.y) topNode = m;
          }
          ctx.font = '600 9.5px "JetBrains Mono Variable", monospace';
          ctx.fillStyle = isActiveCluster ? colors.highlight : colors.textMuted;
          ctx.textAlign = "center";
          ctx.textBaseline = "bottom";
          ctx.fillText(
            `${key.toUpperCase()} · ${String(members.length).padStart(2, "0")}`,
            topNode.x,
            topNode.y - 38
          );
          ctx.restore();
        }
      }

      // Detect reciprocal edges so opposite arcs curve cleanly apart
      const edgePairs = new Set(edges.map((e) => `${e.source}->${e.target}`));

      // 2. Draw edges (curved quadratic arcs for relations, dashed straight lines for hierarchy)
      const activeEdgeLabels: Array<{ x: number; y: number; text: string; color: string }> = [];

      for (const e of edges) {
        const a = byId.get(e.source);
        const b = byId.get(e.target);
        if (!a || !b) continue;

        const isConnected = !activeId || e.source === activeId || e.target === activeId;
        ctx.save();
        ctx.globalAlpha = isConnected ? 1 : 0.14;

        let stroke = colors.edgeRel;
        if (e.kind === "hierarchy") {
          stroke = colors.edgeHier;
          ctx.setLineDash([3, 4]);
          ctx.lineWidth = 1;
        } else {
          ctx.lineWidth = isConnected && activeId ? 1.7 : 1.15;
          if (e.type === "contradicts") {
            stroke = colors.edgeContradicts;
            ctx.lineWidth = 1.8;
          } else if (e.type === "supersedes") {
            stroke = colors.edgeSupersedes;
            ctx.setLineDash([5, 3]);
          } else if (e.type === "depends_on") {
            stroke = colors.edgeDepends;
          }
          if (e.broken) ctx.setLineDash([2, 4]);
        }
        ctx.strokeStyle = stroke;

        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.max(1, Math.hypot(dx, dy));

        if (e.kind === "hierarchy") {
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.stroke();
        } else {
          const hasReverse = edgePairs.has(`${e.target}->${e.source}`);
          const bend = hasReverse ? 24 : Math.min(18, dist * 0.1);
          const nx = -dy / dist;
          const ny = dx / dist;
          const cpx = (a.x + b.x) / 2 + nx * bend;
          const cpy = (a.y + b.y) / 2 + ny * bend;

          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.quadraticCurveTo(cpx, cpy, b.x, b.y);
          ctx.stroke();

          // Directional arrowhead tangent to curve at target
          const angle = Math.atan2(b.y - cpy, b.x - cpx);
          const tipX = b.x - Math.cos(angle) * (b.radius + 5);
          const tipY = b.y - Math.sin(angle) * (b.radius + 5);
          ctx.setLineDash([]);
          ctx.fillStyle = stroke;
          ctx.beginPath();
          ctx.moveTo(tipX, tipY);
          ctx.lineTo(
            tipX - Math.cos(angle - 0.35) * 6,
            tipY - Math.sin(angle - 0.35) * 6
          );
          ctx.lineTo(
            tipX - Math.cos(angle + 0.35) * 6,
            tipY - Math.sin(angle + 0.35) * 6
          );
          ctx.closePath();
          ctx.fill();

          if (activeId && isConnected && e.type !== "wikilink") {
            const mx = 0.25 * a.x + 0.5 * cpx + 0.25 * b.x;
            const my = 0.25 * a.y + 0.5 * cpy + 0.25 * b.y;
            activeEdgeLabels.push({ x: mx, y: my, text: e.type, color: stroke });
          }
        }
        ctx.restore();
      }

      // 3. Draw nodes with distinct geometric shapes & sheet cutout halos
      for (const n of nodes) {
        const searchHit =
          !searchQ ||
          n.label.toLowerCase().includes(searchQ) ||
          n.path.toLowerCase().includes(searchQ);
        const dimmed =
          (activeId !== null && !neighbors.has(n.id)) || (searchQ !== "" && !searchHit);
        const isFocus = n.id === activeId || (searchQ !== "" && searchHit);

        ctx.save();
        ctx.globalAlpha = dimmed ? 0.18 : 1;

        if (n.kind === "directory") {
          const s = 14;
          ctx.fillStyle = colors.dirFill;
          ctx.strokeStyle = isFocus ? colors.highlight : colors.dirStroke;
          ctx.lineWidth = isFocus ? 2 : 1.3;
          ctx.fillRect(n.x - s / 2, n.y - s / 2, s, s);
          ctx.strokeRect(n.x - s / 2, n.y - s / 2, s, s);
          // Subtle architectural center cross
          ctx.beginPath();
          ctx.moveTo(n.x - 3, n.y);
          ctx.lineTo(n.x + 3, n.y);
          ctx.moveTo(n.x, n.y - 3);
          ctx.lineTo(n.x, n.y + 3);
          ctx.stroke();
        } else if (n.kind === "missing") {
          // Linked, but there is no such note
          ctx.beginPath();
          ctx.setLineDash([2.5, 2.5]);
          ctx.arc(n.x, n.y, n.radius, 0, Math.PI * 2);
          ctx.fillStyle = colors.sheet;
          ctx.fill();
          ctx.strokeStyle = isFocus ? colors.highlight : colors.edgeContradicts;
          ctx.lineWidth = 1.4;
          ctx.stroke();
          ctx.setLineDash([]);
        } else if (n.scope === "project") {
          // Project-scoped note: crisp rotated diamond (Verdigris)
          const r = n.radius + 1;
          ctx.beginPath();
          ctx.moveTo(n.x, n.y - r);
          ctx.lineTo(n.x + r, n.y);
          ctx.lineTo(n.x, n.y + r);
          ctx.lineTo(n.x - r, n.y);
          ctx.closePath();
          ctx.fillStyle = colors.docProject;
          ctx.fill();
          ctx.strokeStyle = colors.sheet;
          ctx.lineWidth = 2;
          ctx.stroke();
        } else {
          // Global note: filled circle (Drafting Cobalt) with sheet halo
          ctx.beginPath();
          ctx.arc(n.x, n.y, n.radius, 0, Math.PI * 2);
          ctx.fillStyle = colors.docGlobal;
          ctx.fill();
          ctx.strokeStyle = colors.sheet;
          ctx.lineWidth = 2;
          ctx.stroke();
        }

        if (n.needs_review) {
          ctx.beginPath();
          ctx.setLineDash([3, 2]);
          ctx.arc(n.x, n.y, n.radius + 4, 0, Math.PI * 2);
          ctx.strokeStyle = colors.reviewRing;
          ctx.lineWidth = 1.5;
          ctx.stroke();
          ctx.setLineDash([]);
        } else if (isFocus && n.kind === "doc") {
          ctx.beginPath();
          ctx.arc(n.x, n.y, n.radius + 4.5, 0, Math.PI * 2);
          ctx.strokeStyle = colors.highlight;
          ctx.lineWidth = 1.4;
          ctx.stroke();
        }
        ctx.restore();
      }

      // 4. Mid-edge relation labels when hovering/selecting a node (with vertical collision nudge)
      if (activeEdgeLabels.length > 0) {
        ctx.save();
        ctx.font = '500 9.5px "JetBrains Mono Variable", monospace';
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        const placedEdgeBoxes: Array<{ x1: number; y1: number; x2: number; y2: number }> = [];
        for (const el of activeEdgeLabels) {
          const tw = ctx.measureText(el.text).width + 8;
          let ly = el.y;
          for (let tries = 0; tries < 5; tries++) {
            const box = { x1: el.x - tw / 2 - 2, y1: ly - 8, x2: el.x + tw / 2 + 2, y2: ly + 8 };
            const hit = placedEdgeBoxes.some(
              (b) => !(box.x2 < b.x1 || box.x1 > b.x2 || box.y2 < b.y1 || box.y1 > b.y2)
            );
            if (!hit) {
              placedEdgeBoxes.push(box);
              break;
            }
            ly += tries % 2 === 0 ? 17 * (Math.floor(tries / 2) + 1) : -17 * (Math.floor(tries / 2) + 1);
          }
          ctx.fillStyle = colors.sheet;
          ctx.fillRect(el.x - tw / 2, ly - 7, tw, 14);
          ctx.strokeStyle = el.color;
          ctx.lineWidth = 0.8;
          ctx.strokeRect(el.x - tw / 2, ly - 7, tw, 14);
          ctx.fillStyle = el.color;
          ctx.fillText(el.text, el.x, ly + 0.5);
        }
        ctx.restore();
      }

      // 5. Labels with semantic zoom + greedy bounding-box collision culling
      const placedBoxes: Array<{ x1: number; y1: number; x2: number; y2: number }> = [];
      const sortedForLabels = [...nodes].sort((a, b) => {
        const score = (n: SimNode) =>
          (n.id === activeId ? 1000 : 0) +
          (neighbors.has(n.id) ? 200 : 0) +
          n.degree * 10;
        return score(b) - score(a);
      });

      for (const n of sortedForLabels) {
        const isFocus = n.id === activeId || (activeId !== null && neighbors.has(n.id));
        if (cam.zoom < 0.62 && !isFocus && n.degree < 3 && n.kind === "doc") continue;

        const label = n.label.length > 26 ? `${n.label.slice(0, 24)}…` : n.label;
        ctx.font =
          n.kind === "directory"
            ? '500 10px "JetBrains Mono Variable", monospace'
            : `${isFocus ? "600" : "400"} 11px "Schibsted Grotesk Variable", sans-serif`;
        const tw = ctx.measureText(label).width;
        const lx = n.x;
        const ly = n.y + n.radius + 6;
        const box = {
          x1: lx - tw / 2 - 4,
          y1: ly - 2,
          x2: lx + tw / 2 + 4,
          y2: ly + 14,
        };

        const overlaps = placedBoxes.some(
          (b) => !(box.x2 < b.x1 || box.x1 > b.x2 || box.y2 < b.y1 || box.y1 > b.y2)
        );
        if (overlaps && n.id !== activeId) continue;
        placedBoxes.push(box);

        ctx.save();
        ctx.globalAlpha = activeId && !neighbors.has(n.id) ? 0.18 : 1;
        ctx.fillStyle = colors.sheet;
        ctx.fillRect(lx - tw / 2 - 2, ly - 1, tw + 4, 13);
        ctx.fillStyle = isFocus ? colors.text : colors.textMuted;
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        ctx.fillText(label, lx, ly);
        ctx.restore();
      }

      ctx.restore();
    };

    const tick = () => {
      const moving = alpha > 0.02 || draggingRef.current !== null;
      if (moving) stepPhysics();
      draw();
      running = moving;
      if (moving) rafId = requestAnimationFrame(tick);
    };

    const wake = (energy = 0) => {
      alpha = Math.max(alpha, energy);
      if (running) return;
      running = true;
      rafId = requestAnimationFrame(tick);
    };

    wakeRef.current = wake;
    wake(0.85);
    void document.fonts.ready.then(() => wake());
    const resized = new ResizeObserver(() => wake());
    resized.observe(canvas);
    return () => {
      wakeRef.current = () => {};
      resized.disconnect();
      cancelAnimationFrame(rafId);
    };
  }, [theme, graph, layoutSeed, showHulls]);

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
      const hitR = n.radius + 8;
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
      wakeRef.current(0.3);
      return;
    }
    if (panningRef.current) {
      movedDuringPointerRef.current = true;
      const dx = (e.clientX - panningRef.current.startX) / cameraRef.current.zoom;
      const dy = (e.clientY - panningRef.current.startY) / cameraRef.current.zoom;
      cameraRef.current.x = panningRef.current.origX + dx;
      cameraRef.current.y = panningRef.current.origY + dy;
      wakeRef.current();
      return;
    }
    const hit = hitTest(world.x, world.y);
    if (hoveredRef.current !== (hit?.id ?? null)) {
      hoveredRef.current = hit?.id ?? null;
      wakeRef.current();
    }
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

  // React listens to the wheel passively, which would let the page scroll as well
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.1 : 0.91;
      const next = Math.max(0.3, Math.min(3.0, cameraRef.current.zoom * factor));
      cameraRef.current.zoom = next;
      setZoomPct(Math.round(next * 100));
      wakeRef.current();
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, []);

  const selectedEdges = useMemo(() => {
    if (!selectedNode) return [];
    return graph.edges.filter(
      (e) => e.source === selectedNode.id || e.target === selectedNode.id
    );
  }, [graph.edges, selectedNode]);

  const missingCount = graph.nodes.filter((n) => n.kind === "missing").length;
  const docCount = graph.nodes.filter((n) => n.kind === "doc").length;
  const relCount = graph.edges.filter((e) => e.kind === "relation").length;

  return (
    <div className="graph-view">
      {/* Flush Swiss Control Sub-Ribbon */}
      <div className="graph-ribbon">
        <div className="ribbon-group">
          <button
            type="button"
            className={`mode-btn ${flatten ? "active" : ""}`}
            onClick={() => setFlatten(true)}
          >
            CLUSTERED
          </button>
          <button
            type="button"
            className={`mode-btn ${!flatten ? "active" : ""}`}
            onClick={() => setFlatten(false)}
          >
            HIERARCHY
          </button>
        </div>

        <div className="ribbon-group">
          <button
            type="button"
            className={`sq-toggle ${showHulls ? "on" : ""}`}
            onClick={() => setShowHulls((v) => !v)}
          >
            <span className="sq-box" />
            HULLS
          </button>
          <button
            type="button"
            className={`sq-toggle ${showRelations ? "on" : ""}`}
            onClick={() => setShowRelations((v) => !v)}
          >
            <span className="sq-box" />
            RELATIONS
          </button>
        </div>

        <div className="ribbon-group">
          {(["", "global", "project"] as const).map((s) => (
            <button
              key={s || "all"}
              type="button"
              className={`mode-btn ${scope === s ? "active" : ""}`}
              onClick={() => setScope(s)}
            >
              {s === "" ? "ALL" : s.toUpperCase()}
            </button>
          ))}
        </div>

        <div className="ribbon-group">
          {directories.length > 0 && (
            <select
              className="ribbon-select"
              value={directory}
              onChange={(e) => setDirectory(e.target.value)}
            >
              <option value="">ALL DIRS</option>
              {directories.map((d) => (
                <option key={d} value={d}>
                  {d}/
                </option>
              ))}
            </select>
          )}
          <input
            type="search"
            className="ribbon-input"
            placeholder="Find node..."
            value={nodeSearch}
            title="Enter selects the node"
            onChange={(e) => setNodeSearch(e.target.value)}
            onKeyDown={(e) => {
              const query = nodeSearch.trim().toLowerCase();
              if (e.key === "Enter" && query) setSelectedNode(findNode(query) ?? null);
            }}
            style={{ width: 148 }}
          />
        </div>

        <div className="ribbon-group" style={{ marginLeft: "auto", borderRight: "none" }}>
          <span className="mono muted" style={{ fontSize: 10.5 }}>
            {zoomPct}%
          </span>
          <button type="button" className="btn" onClick={fitView}>
            FIT
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => setLayoutSeed((s) => s + 1)}
          >
            RESET
          </button>
        </div>
      </div>

      <div className="graph-body">
        <div className="graph-stage">
          <canvas
            ref={canvasRef}
            className="graph-canvas"
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onDoubleClick={onDoubleClick}
          />

          <div className="graph-key">
            <span>
              <span style={{ color: "var(--accent)" }}>●</span> GLOBAL
            </span>
            <span>
              <span style={{ color: "var(--scope-project)" }}>◆</span> PROJECT
            </span>
            <span>
              <span style={{ color: "var(--signal-danger)" }}>◌</span> REVIEW
            </span>
            {!flatten && <span>□ DIR</span>}
            {missingCount > 0 && (
              <span>
                <span style={{ color: "var(--signal-danger)" }}>◯</span> MISSING ·{" "}
                {String(missingCount).padStart(2, "0")}
              </span>
            )}
            <span style={{ color: "var(--rule-strong)" }}>|</span>
            <span>
              {String(docCount).padStart(2, "0")} NODES ·{" "}
              {String(relCount).padStart(2, "0")} EDGES
            </span>
          </div>

          {error && <div className="rail-empty error">{error}</div>}
          {graph.nodes.length === 0 && !error && (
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
                <h2>00 GRAPH NODES</h2>
                <p>
                  Ingest Markdown notes and connect them via relations or [[wikilinks]]
                  to populate the spatial archive.
                </p>
              </div>
            </div>
          )}
        </div>

        {selectedNode && (
          <aside className="graph-drawer">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="mono muted" style={{ fontSize: 10.5, letterSpacing: "0.08em" }}>
                {selectedNode.kind === "directory"
                  ? "□ DIRECTORY"
                  : selectedNode.kind === "missing"
                    ? "◯ MISSING NOTE"
                  : selectedNode.scope === "project"
                    ? "◆ PROJECT NOTE"
                    : "● GLOBAL NOTE"}
              </span>
              <button
                type="button"
                className="btn btn-ghost"
                style={{ padding: "1px 6px" }}
                onClick={() => setSelectedNode(null)}
              >
                ×
              </button>
            </div>

            <div>
              <h3>{selectedNode.label}</h3>
              <div className="ledger-sub" style={{ marginTop: 4 }}>
                {selectedNode.path}
              </div>
            </div>

            {selectedNode.summary && (
              <p style={{ margin: 0, fontSize: 13, color: "var(--ink-secondary)" }}>
                {selectedNode.summary}
              </p>
            )}

            <div className="spec-ledger" style={{ marginBottom: 0 }}>
              {selectedNode.votes && (
                <div className="spec-row">
                  <span className="spec-key">VOTES</span>
                  <span className="spec-val">
                    ▲{selectedNode.votes.up} ▼{selectedNode.votes.down}
                  </span>
                </div>
              )}
              {selectedNode.origin_repo && (
                <div className="spec-row">
                  <span className="spec-key">ORIGIN</span>
                  <span className="spec-val" style={{ fontSize: 10.5 }}>
                    {selectedNode.origin_repo}
                  </span>
                </div>
              )}
              {selectedNode.tags.length > 0 && (
                <div className="spec-row">
                  <span className="spec-key">TAGS</span>
                  <span className="spec-val" style={{ fontSize: 10.5 }}>
                    {selectedNode.tags.join(" / ")}
                  </span>
                </div>
              )}
            </div>

            {selectedEdges.length > 0 && (
              <div>
                <div className="rail-section-head">
                  <h4 className="rail-heading">
                    CONNECTIONS · {String(selectedEdges.length).padStart(2, "0")}
                  </h4>
                </div>
                <div className="ledger-list">
                  {selectedEdges.slice(0, 10).map((e, idx) => {
                    const other = e.source === selectedNode.id ? e.target : e.source;
                    const dir = e.source === selectedNode.id ? "→" : "←";
                    const cleanOther = other.replace(/^dir:/, "");
                    const isDocTarget = graph.nodes.find((n) => n.id === other)?.kind === "doc";
                    return (
                      <div key={`${e.source}-${e.target}-${idx}`} className="ledger-row">
                        <span className="ledger-arrow">{dir}</span>
                        <button
                          type="button"
                          className="ledger-btn"
                          disabled={!isDocTarget}
                          onClick={() => isDocTarget && onOpenDoc(cleanOther)}
                        >
                          <span className="ledger-sub" style={{ color: "var(--ink)" }}>
                            {cleanOther}
                          </span>
                        </button>
                        <span className={`rel-type-text ${e.type}`}>{e.type}</span>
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
                style={{ width: "100%", justifyContent: "center", padding: "7px 10px" }}
                onClick={() => onOpenDoc(selectedNode.path)}
              >
                OPEN NOTE ↗
              </button>
            )}
          </aside>
        )}
      </div>
    </div>
  );
}
