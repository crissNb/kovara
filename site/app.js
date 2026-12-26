(() => {
  "use strict";

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const root = document.documentElement;

  // Theme toggle
  const saved = window.localStorage.getItem("kovara-site-theme");
  root.setAttribute("data-theme", saved === "dark" ? "dark" : "light");
  document.getElementById("theme-toggle")?.addEventListener("click", () => {
    const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
    root.setAttribute("data-theme", next);
    window.localStorage.setItem("kovara-site-theme", next);
  });

  // Quick-install tabs
  const CMDS = {
    claude: "/plugin install kovara --marketplace crissNb/kovara",
    codex: "codex plugin marketplace add https://github.com/crissNb/kovara.git",
    opencode: "opencode mcp add kovara --global -- kovara-mcp && kovara-cli setup -H opencode",
    antigravity: "agy plugin install https://github.com/crissNb/kovara/tree/main/plugins/kovara",
    uv: "uv tool install git+https://github.com/crissNb/kovara && kovara-cli setup",
  };
  const cmdEl = document.getElementById("install-cmd");
  document.querySelectorAll(".qi-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".qi-tab").forEach((t) => {
        t.classList.remove("active");
        t.setAttribute("aria-selected", "false");
      });
      tab.classList.add("active");
      tab.setAttribute("aria-selected", "true");
      const k = tab.getAttribute("data-harness");
      if (cmdEl && k && CMDS[k]) cmdEl.textContent = CMDS[k];
    });
  });

  async function copy(text, btn) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    const prev = btn.textContent;
    btn.textContent = "Copied";
    btn.classList.add("copied");
    setTimeout(() => {
      btn.textContent = prev;
      btn.classList.remove("copied");
    }, 1200);
  }

  document.getElementById("copy-cmd")?.addEventListener("click", (e) => {
    if (cmdEl) void copy(cmdEl.textContent || "", e.currentTarget);
  });
  document.querySelectorAll("[data-copy]").forEach((btn) => {
    btn.addEventListener("click", () => {
      void copy(btn.getAttribute("data-copy") || "", btn);
    });
  });

  // UI screenshot toggle
  document.querySelectorAll("[data-shot]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-shot]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const target = btn.getAttribute("data-shot");
      document.getElementById("shot-notes")?.classList.toggle("active", target === "notes");
      document.getElementById("shot-graph")?.classList.toggle("active", target === "graph");
    });
  });

  // Scroll reveals
  const reveals = document.querySelectorAll(".reveal");
  if (!reducedMotion && "IntersectionObserver" in window) {
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.classList.add("visible");
            io.unobserve(entry.target);
          }
        }
      },
      { threshold: 0.08 }
    );
    reveals.forEach((el) => io.observe(el));
  } else {
    reveals.forEach((el) => el.classList.add("visible"));
  }

  // Interactive Live Archive Canvas + Real Markdown Preview Panel
  const canvas = document.getElementById("archive-canvas");
  const traceEl = document.getElementById("live-trace");
  const panelPath = document.getElementById("p-path");
  const panelMd = document.getElementById("p-md");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");

  let activeRepo = "kovara"; // kovara | other
  document.querySelectorAll("[data-repo]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-repo]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      activeRepo = btn.getAttribute("data-repo") || "kovara";
    });
  });

  const HARNESSES = [
    { label: "Claude Code", nx: 0.14, ny: 0.11 },
    { label: "Codex", nx: 0.38, ny: 0.11 },
    { label: "OpenCode", nx: 0.62, ny: 0.11 },
    { label: "Antigravity", nx: 0.86, ny: 0.11 },
  ];

  const NODES = [
    {
      id: "databases/sqlite-fts5.md",
      label: "sqlite-fts5",
      cluster: "databases",
      scope: "global",
      nx: 0.33,
      ny: 0.5,
      r: 8.5,
      md: `---
title: SQLite FTS5 BM25 Ranking
scope: global
tags: [sqlite, search]
relations:
  - target: databases/sqlite-wal.md
    type: depends_on
votes: { up: 2, down: 0 }
---

Weight title (6.0) and path (3.0)
above body text (1.0). Pair FTS5
syncs with [[databases/sqlite-wal]].`,
    },
    {
      id: "databases/sqlite-wal.md",
      label: "sqlite-wal",
      cluster: "databases",
      scope: "global",
      nx: 0.19,
      ny: 0.38,
      r: 7,
      md: `---
title: SQLite WAL Concurrency
scope: global
tags: [sqlite]
votes: { up: 1, down: 0 }
---

Set PRAGMA busy_timeout=5000
before PRAGMA journal_mode=WAL
so parallel MCP and CLI calls
never hit SQLITE_BUSY.`,
    },
    {
      id: "databases/hybrid-rrf.md",
      label: "hybrid-rrf",
      cluster: "databases",
      scope: "global",
      nx: 0.4,
      ny: 0.35,
      r: 7,
      md: `---
title: Hybrid BM25 + Vector RRF
scope: global
relations:
  - target: databases/sqlite-fts5.md
    type: depends_on
votes: { up: 1, down: 0 }
---

Fuse FTS5 BM25 with optional
local Ollama or fastembed vectors
using k=60 and a 0.32 cosine floor.`,
    },
    {
      id: "preferences/git-commits.md",
      label: "git-commits",
      cluster: "preferences",
      scope: "global",
      nx: 0.24,
      ny: 0.8,
      r: 8,
      md: `---
title: Semantic Commits
scope: global
pinned: true
votes: { up: 3, down: 0 }
---

Keep commits small and atomic.
Use feat:, fix:, chore:, docs:.
Always applies across every repo.`,
    },
    {
      id: "tooling/uv-workflow.md",
      label: "uv-workflow",
      cluster: "preferences",
      scope: "global",
      nx: 0.42,
      ny: 0.78,
      r: 7,
      md: `---
title: Python Workflow with uv
scope: global
tags: [python, uv]
votes: { up: 2, down: 0 }
---

Prefer uv sync and uv run over
manual venv activation or poetry.`,
    },
    {
      id: "kovara/mcp-tool-surface.md",
      label: "mcp-tool-surface",
      cluster: "kovara",
      scope: "project",
      nx: 0.69,
      ny: 0.5,
      r: 8.5,
      md: `---
title: Minimal Two-Tool MCP
scope: project
origin:
  repo: github.com/crissnb/kovara
relations:
  - target: databases/sqlite-fts5.md
    type: depends_on
  - target: kovara/legacy-roots.md
    type: supersedes
votes: { up: 2, down: 0 }
---

Expose only search_kb and read_kb.
Visible only inside kovara.`,
    },
    {
      id: "kovara/plugin-bundle.md",
      label: "plugin-bundle",
      cluster: "kovara",
      scope: "project",
      nx: 0.83,
      ny: 0.41,
      r: 7,
      md: `---
title: Plugin Subdirectory Layout
scope: project
origin:
  repo: github.com/crissnb/kovara
relations:
  - target: kovara/mcp-tool-surface.md
    type: part_of
votes: { up: 1, down: 0 }
---

Ship portable manifests inside
plugins/kovara/ for Claude Code,
Codex, Cursor, and Antigravity.`,
    },
    {
      id: "kovara/legacy-roots.md",
      label: "legacy-roots",
      cluster: "kovara",
      scope: "project",
      review: true,
      nx: 0.78,
      ny: 0.71,
      r: 7,
      md: `---
title: MCP Roots Scoping [review]
scope: project
origin:
  repo: github.com/crissnb/kovara
votes: { up: 0, down: 2 }
---

> [!WARNING] Superseded by
> kovara/mcp-tool-surface.md

MCP roots/list is deprecated;
pass explicit cwd instead.`,
    },
  ];

  const EDGES = [
    { s: "databases/sqlite-fts5.md", t: "databases/sqlite-wal.md", type: "depends_on" },
    { s: "databases/sqlite-fts5.md", t: "databases/hybrid-rrf.md", type: "related" },
    { s: "databases/hybrid-rrf.md", t: "databases/sqlite-fts5.md", type: "depends_on" },
    { s: "kovara/mcp-tool-surface.md", t: "databases/sqlite-fts5.md", type: "depends_on" },
    { s: "kovara/plugin-bundle.md", t: "kovara/mcp-tool-surface.md", type: "part_of" },
    { s: "kovara/mcp-tool-surface.md", t: "kovara/legacy-roots.md", type: "supersedes" },
    { s: "preferences/git-commits.md", t: "tooling/uv-workflow.md", type: "related" },
    { s: "tooling/uv-workflow.md", t: "databases/sqlite-fts5.md", type: "related" },
  ];

  const simNodes = NODES.map((n, i) => ({
    ...n,
    x: 0,
    y: 0,
    ox: 0,
    oy: 0,
    phase: i * 1.1,
    flash: 0,
  }));
  const byId = new Map(simNodes.map((n) => [n.id, n]));

  let selectedNode = simNodes[0];
  let hoveredNode = null;
  let draggingNode = null;
  const pulses = [];
  let width = 720;
  let height = 450;
  let tNow = 0;

  function showPanel(node) {
    selectedNode = node;
    if (panelPath) panelPath.textContent = node.id;
    if (panelMd) panelMd.textContent = node.md;
  }
  showPanel(simNodes[0]);

  function layout() {
    const rect = canvas.getBoundingClientRect();
    width = rect.width || 720;
    height = rect.height || 450;
    for (const n of simNodes) {
      n.ox = n.nx * width;
      n.oy = n.ny * height;
      if (n.x === 0 && n.y === 0) {
        n.x = n.ox;
        n.y = n.oy;
      }
    }
  }

  function inScope(n) {
    return n.scope === "global" || activeRepo === "kovara";
  }

  function spawnPulse() {
    const pool = simNodes.filter(inScope);
    if (!pool.length) return;
    const h = HARNESSES[Math.floor(Math.random() * HARNESSES.length)];
    const target = pool[Math.floor(Math.random() * pool.length)];
    const op = ["search_kb", "read_kb", "vote up"][Math.floor(Math.random() * 3)];
    pulses.push({
      hx: h.nx * width,
      hy: h.ny * height + 13,
      target,
      u: 0,
      speed: 0.014 + Math.random() * 0.007,
    });
    if (traceEl) traceEl.textContent = `${h.label} → ${op}(${target.id})`;
  }

  function colors() {
    const dark = root.getAttribute("data-theme") === "dark";
    return dark
      ? {
          sheet: "#14171C",
          grid: "rgba(238,241,245,0.036)",
          text: "#EEF1F5",
          muted: "#8C96A3",
          global: "#6096FF",
          project: "#3EC4AE",
          warn: "#E5A43B",
          danger: "#F05D54",
          edge: "rgba(159,169,181,0.34)",
          hullFill: "rgba(96,150,255,0.045)",
          hullStroke: "rgba(159,169,181,0.22)",
          stationBg: "#1B1F26",
          stationStroke: "#37414F",
        }
      : {
          sheet: "#FFFFFF",
          grid: "rgba(17,19,21,0.04)",
          text: "#111315",
          muted: "#6B737D",
          global: "#1144AA",
          project: "#0D6E5E",
          warn: "#9F5B00",
          danger: "#C8281E",
          edge: "rgba(74,81,89,0.28)",
          hullFill: "rgba(17,68,170,0.03)",
          hullStroke: "rgba(118,126,135,0.28)",
          stationBg: "#F6F7F5",
          stationStroke: "#BCC2B8",
        };
  }

  function drawHull(members, pad, fill, stroke, label, labelColor) {
    let minX = Infinity,
      maxX = -Infinity,
      minY = Infinity;
    for (const m of members) {
      if (m.x < minX) minX = m.x;
      if (m.x > maxX) maxX = m.x;
      if (m.y < minY) minY = m.y;
    }
    ctx.save();
    ctx.fillStyle = fill;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 4]);
    if (members.length === 2) {
      const [a, b] = members;
      const ang = Math.atan2(b.y - a.y, b.x - a.x);
      ctx.beginPath();
      ctx.arc(a.x, a.y, pad, ang + Math.PI / 2, ang + (Math.PI * 3) / 2);
      ctx.arc(b.x, b.y, pad, ang - Math.PI / 2, ang + Math.PI / 2);
      ctx.closePath();
    } else {
      const cx = members.reduce((s, m) => s + m.x, 0) / members.length;
      const cy = members.reduce((s, m) => s + m.y, 0) / members.length;
      const sorted = [...members].sort(
        (a, b) => Math.atan2(a.y - cy, a.x - cx) - Math.atan2(b.y - cy, b.x - cx)
      );
      const exp = sorted.map((p) => {
        const dx = p.x - cx;
        const dy = p.y - cy;
        const d = Math.max(1, Math.hypot(dx, dy));
        return { x: p.x + (dx / d) * pad, y: p.y + (dy / d) * pad };
      });
      ctx.beginPath();
      const n = exp.length;
      ctx.moveTo((exp[n - 1].x + exp[0].x) / 2, (exp[n - 1].y + exp[0].y) / 2);
      for (let i = 0; i < n; i++) {
        const cur = exp[i];
        const nxt = exp[(i + 1) % n];
        ctx.quadraticCurveTo(cur.x, cur.y, (cur.x + nxt.x) / 2, (cur.y + nxt.y) / 2);
      }
      ctx.closePath();
    }
    ctx.fill();
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.font = '500 10px "JetBrains Mono", monospace';
    ctx.fillStyle = labelColor;
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";
    ctx.fillText(`${label}/`, (minX + maxX) / 2, minY - pad - 4);
    ctx.restore();
  }

  function frame() {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    if (Math.abs(rect.width - width) > 2 || Math.abs(rect.height - height) > 2) layout();
    if (canvas.width !== Math.floor(width * dpr) || canvas.height !== Math.floor(height * dpr)) {
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
    }

    const c = colors();
    tNow += reducedMotion ? 0 : 0.015;

    for (const n of simNodes) {
      if (draggingNode === n) continue;
      const dx = reducedMotion ? 0 : Math.cos(tNow * 0.65 + n.phase) * 5;
      const dy = reducedMotion ? 0 : Math.sin(tNow * 0.55 + n.phase * 1.2) * 4;
      n.x += (n.ox + dx - n.x) * 0.08;
      n.y += (n.oy + dy - n.y) * 0.08;
      n.flash = Math.max(0, n.flash - 0.025);
    }

    if (!reducedMotion && Math.random() < 0.024 && pulses.length < 3) spawnPulse();

    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.fillStyle = c.sheet;
    ctx.fillRect(0, 0, width, height);

    // Subtle hairline grid
    ctx.beginPath();
    ctx.strokeStyle = c.grid;
    ctx.lineWidth = 1;
    for (let x = 0; x <= width; x += 40) {
      ctx.moveTo(x, 0);
      ctx.lineTo(x, height);
    }
    for (let y = 0; y <= height; y += 40) {
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
    }
    ctx.stroke();

    // Cluster hulls
    const groups = new Map();
    for (const n of simNodes) {
      const arr = groups.get(n.cluster) || [];
      arr.push(n);
      groups.set(n.cluster, arr);
    }
    for (const [name, members] of groups.entries()) {
      ctx.save();
      ctx.globalAlpha = name === "kovara" && activeRepo === "other" ? 0.16 : 1;
      drawHull(
        members,
        28,
        c.hullFill,
        c.hullStroke,
        name,
        name === "kovara" ? c.project : c.muted
      );
      ctx.restore();
    }

    // Harness stations
    ctx.save();
    ctx.font = '500 10.5px "JetBrains Mono", monospace';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const h of HARNESSES) {
      const hx = h.nx * width;
      const hy = h.ny * height;
      const bw = ctx.measureText(h.label).width + 18;
      ctx.fillStyle = c.stationBg;
      ctx.strokeStyle = c.stationStroke;
      ctx.lineWidth = 1;
      ctx.fillRect(hx - bw / 2, hy - 12, bw, 24);
      ctx.strokeRect(hx - bw / 2, hy - 12, bw, 24);
      ctx.fillStyle = c.text;
      ctx.fillText(h.label, hx, hy + 0.5);
    }
    ctx.restore();

    const focus = hoveredNode || selectedNode;
    const nbrs = new Set();
    if (focus) {
      nbrs.add(focus.id);
      for (const e of EDGES) {
        if (e.s === focus.id) nbrs.add(e.t);
        if (e.t === focus.id) nbrs.add(e.s);
      }
    }

    // Relation edges
    for (const e of EDGES) {
      const a = byId.get(e.s);
      const b = byId.get(e.t);
      if (!a || !b) continue;
      const visible = inScope(a) && inScope(b);
      const linked = !focus || e.s === focus.id || e.t === focus.id;
      ctx.save();
      ctx.globalAlpha = !visible ? 0.1 : linked ? 1 : 0.2;
      let stroke = c.edge;
      ctx.lineWidth = focus && linked ? 1.6 : 1.1;
      if (e.type === "depends_on") stroke = c.global;
      else if (e.type === "supersedes") {
        stroke = c.warn;
        ctx.setLineDash([5, 3]);
      }
      ctx.strokeStyle = stroke;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const d = Math.max(1, Math.hypot(dx, dy));
      const cpx = (a.x + b.x) / 2 - (dy / d) * 15;
      const cpy = (a.y + b.y) / 2 + (dx / d) * 15;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.quadraticCurveTo(cpx, cpy, b.x, b.y);
      ctx.stroke();
      ctx.setLineDash([]);

      const ang = Math.atan2(b.y - cpy, b.x - cpx);
      const tx = b.x - Math.cos(ang) * (b.r + 5);
      const ty = b.y - Math.sin(ang) * (b.r + 5);
      ctx.fillStyle = stroke;
      ctx.beginPath();
      ctx.moveTo(tx, ty);
      ctx.lineTo(tx - Math.cos(ang - 0.35) * 5.5, ty - Math.sin(ang - 0.35) * 5.5);
      ctx.lineTo(tx - Math.cos(ang + 0.35) * 5.5, ty - Math.sin(ang + 0.35) * 5.5);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }

    // Live pulses
    for (let i = pulses.length - 1; i >= 0; i--) {
      const p = pulses[i];
      p.u += p.speed;
      const sx = p.hx;
      const sy = p.hy;
      const ex = p.target.x;
      const ey = p.target.y;
      const cpx = (sx + ex) / 2;
      const cpy = sy + (ey - sy) * 0.35;
      const col = p.target.scope === "project" ? c.project : c.global;
      const u = Math.min(1, p.u);
      const px = (1 - u) * (1 - u) * sx + 2 * (1 - u) * u * cpx + u * u * ex;
      const py = (1 - u) * (1 - u) * sy + 2 * (1 - u) * u * cpy + u * u * ey;

      ctx.save();
      ctx.strokeStyle = col;
      ctx.globalAlpha = Math.sin(u * Math.PI) * 0.32;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(sx, sy);
      ctx.quadraticCurveTo(cpx, cpy, ex, ey);
      ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.fillStyle = col;
      ctx.fillRect(px - 2.5, py - 2.5, 5, 5);
      ctx.restore();

      if (p.u >= 1) {
        p.target.flash = 1;
        pulses.splice(i, 1);
      }
    }

    // Nodes
    for (const n of simNodes) {
      const visible = inScope(n);
      const dimmed = !visible || (focus && !nbrs.has(n.id));
      const isFocus = focus === n;

      ctx.save();
      ctx.globalAlpha = dimmed ? 0.16 : 1;

      if (n.flash > 0.02) {
        ctx.beginPath();
        ctx.arc(n.x, n.y, n.r + 3 + (1 - n.flash) * 14, 0, Math.PI * 2);
        ctx.strokeStyle = n.scope === "project" ? c.project : c.global;
        ctx.globalAlpha = n.flash * 0.5;
        ctx.lineWidth = 1.4;
        ctx.stroke();
        ctx.globalAlpha = dimmed ? 0.16 : 1;
      }

      if (n.scope === "project") {
        const r = n.r + 1;
        ctx.beginPath();
        ctx.moveTo(n.x, n.y - r);
        ctx.lineTo(n.x + r, n.y);
        ctx.lineTo(n.x, n.y + r);
        ctx.lineTo(n.x - r, n.y);
        ctx.closePath();
        ctx.fillStyle = c.project;
        ctx.fill();
        ctx.strokeStyle = c.sheet;
        ctx.lineWidth = 2;
        ctx.stroke();
      } else {
        ctx.beginPath();
        ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
        ctx.fillStyle = c.global;
        ctx.fill();
        ctx.strokeStyle = c.sheet;
        ctx.lineWidth = 2;
        ctx.stroke();
      }

      if (n.review) {
        ctx.beginPath();
        ctx.setLineDash([3, 2]);
        ctx.arc(n.x, n.y, n.r + 4, 0, Math.PI * 2);
        ctx.strokeStyle = c.danger;
        ctx.lineWidth = 1.4;
        ctx.stroke();
        ctx.setLineDash([]);
      } else if (isFocus) {
        ctx.beginPath();
        ctx.arc(n.x, n.y, n.r + 4.5, 0, Math.PI * 2);
        ctx.strokeStyle = n.scope === "project" ? c.project : c.global;
        ctx.lineWidth = 1.4;
        ctx.stroke();
      }

      ctx.font = `${isFocus ? "600" : "400"} 10.5px "JetBrains Mono", monospace`;
      const tw = ctx.measureText(n.label).width;
      ctx.fillStyle = c.sheet;
      ctx.fillRect(n.x - tw / 2 - 3, n.y + n.r + 5, tw + 6, 13);
      ctx.fillStyle = isFocus ? c.text : c.muted;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.fillText(n.label, n.x, n.y + n.r + 6);
      ctx.restore();
    }

    ctx.restore();
    requestAnimationFrame(frame);
  }

  function hit(x, y) {
    for (let i = simNodes.length - 1; i >= 0; i--) {
      const n = simNodes[i];
      if (Math.hypot(x - n.x, y - n.y) <= n.r + 10) return n;
    }
    return null;
  }

  canvas.addEventListener("pointermove", (e) => {
    const r = canvas.getBoundingClientRect();
    const x = e.clientX - r.left;
    const y = e.clientY - r.top;
    if (draggingNode) {
      draggingNode.x = x;
      draggingNode.y = y;
      draggingNode.ox = x;
      draggingNode.oy = y;
      return;
    }
    hoveredNode = hit(x, y);
  });

  canvas.addEventListener("pointerdown", (e) => {
    const r = canvas.getBoundingClientRect();
    const h = hit(e.clientX - r.left, e.clientY - r.top);
    if (h) {
      draggingNode = h;
      showPanel(h);
    }
  });

  window.addEventListener("pointerup", () => {
    draggingNode = null;
  });

  canvas.addEventListener("pointerleave", () => {
    hoveredNode = null;
  });

  layout();
  if (!reducedMotion) spawnPulse();
  requestAnimationFrame(frame);
})();
