/* KOVARA Frontpage Interactive Engine
   1. Multi-harness animated Canvas topology with directory convex hulls + live signal pulses
   2. Live MCP/CLI workflow simulator with typewriter playback
   3. Install command tabs, Web UI screenshot switcher, theme toggle, scroll reveals */

(() => {
  "use strict";

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ---------------------------------------------------------------------------
  // 1. Theme Toggle
  // ---------------------------------------------------------------------------
  const root = document.documentElement;
  const themeBtn = document.getElementById("theme-toggle");
  const themeLabel = document.getElementById("theme-label");

  function setTheme(theme) {
    root.setAttribute("data-theme", theme);
    window.localStorage.setItem("kovara-site-theme", theme);
    if (themeLabel) themeLabel.textContent = theme === "light" ? "DARK" : "LIGHT";
  }

  const savedTheme = window.localStorage.getItem("kovara-site-theme");
  setTheme(savedTheme === "dark" ? "dark" : "light");

  themeBtn?.addEventListener("click", () => {
    const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
    setTheme(next);
  });

  // ---------------------------------------------------------------------------
  // 2. Quick-Install Tabs & Copy Buttons
  // ---------------------------------------------------------------------------
  const INSTALL_CMDS = {
    claude: "/plugin install kovara --marketplace crissNb/kovara",
    codex: "codex plugin marketplace add https://github.com/crissNb/kovara.git",
    opencode: "opencode mcp add kovara --global -- kovara-mcp && kovara-cli setup -H opencode",
    antigravity: "agy plugin install https://github.com/crissNb/kovara/tree/main/plugins/kovara",
    cli: "uv tool install git+https://github.com/crissNb/kovara && kovara-cli setup",
  };

  const cmdEl = document.getElementById("install-cmd");
  const copyBtn = document.getElementById("copy-cmd-btn");

  document.querySelectorAll(".install-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".install-tab").forEach((t) => {
        t.classList.remove("active");
        t.setAttribute("aria-selected", "false");
      });
      tab.classList.add("active");
      tab.setAttribute("aria-selected", "true");
      const key = tab.getAttribute("data-harness");
      if (cmdEl && key && INSTALL_CMDS[key]) {
        cmdEl.textContent = INSTALL_CMDS[key];
      }
    });
  });

  async function copyText(text, btn) {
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
    btn.textContent = "COPIED";
    btn.classList.add("copied");
    setTimeout(() => {
      btn.textContent = prev;
      btn.classList.remove("copied");
    }, 1400);
  }

  copyBtn?.addEventListener("click", () => {
    if (cmdEl) void copyText(cmdEl.textContent || "", copyBtn);
  });

  document.querySelectorAll(".mini-copy").forEach((btn) => {
    btn.addEventListener("click", () => {
      const text = btn.getAttribute("data-copy") || "";
      void copyText(text, btn);
    });
  });

  // ---------------------------------------------------------------------------
  // 3. Screenshot Switcher
  // ---------------------------------------------------------------------------
  document.querySelectorAll(".showcase-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".showcase-tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      const target = tab.getAttribute("data-shot");
      document.getElementById("shot-notes")?.classList.toggle("active", target === "notes");
      document.getElementById("shot-graph")?.classList.toggle("active", target === "graph");
    });
  });

  // ---------------------------------------------------------------------------
  // 4. Scroll Reveal Observer
  // ---------------------------------------------------------------------------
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

  // ---------------------------------------------------------------------------
  // 5. Interactive Live Workflow Simulator
  // ---------------------------------------------------------------------------
  const SCENARIOS = {
    search: {
      harness: "HARNESS: CLAUDE CODE → KOVARA-MCP",
      latency: "11ms · SQLITE FTS5 + 1-HOP GRAPH",
      badge: "MCP READ-ONLY",
      command: 'search_kb(query="porter unicode61", cwd="/Users/dev/kovara")',
      output: [
        "Found 2 ranked result(s):",
        "1. `databases/sqlite-fts5.md` — **SQLite FTS5 BM25 Ranking**",
        "   (score=1.42, scope=global, votes=+2/-0, relations=2)",
        "   § Column Weighting (L14-L28)",
        "   Weight title and path columns higher than body text.",
        "2. `databases/sqlite-wal.md` — **SQLite WAL Concurrency**",
        "   (score=0.58, scope=global, votes=+1/-0 [via-graph])",
        "   Linked via depends_on from databases/sqlite-fts5.md.",
      ].join("\n"),
      title: "1-Hop Graph Expansion catches prerequisites automatically",
      desc: "Even though 'porter unicode61' never appears inside sqlite-wal.md, Kovara follows the typed depends_on edge from the top seed hit and surfaces the concurrency requirement in the same search call.",
      signals: [
        ["TOOLS EXPOSED", "search_kb + read_kb only"],
        ["WORKSPACE FILTER", "github.com/crissnb/kovara"],
        ["RANKING BOOST", "BM25 × Vote × Freshness"],
        ["1-HOP EDGE", "depends_on → sqlite-wal.md"],
      ],
    },
    read: {
      harness: "HARNESS: CODEX → KOVARA-MCP",
      latency: "4ms · FUZZY STEM + SECTION SLICE",
      badge: "PROGRESSIVE READ",
      command: 'read_kb(path="sqlite-fts5", section="Concurrency")',
      output: [
        "<!-- databases/sqlite-fts5.md § Concurrency (L21-L34/42) -->",
        "## Concurrency",
        "",
        "Always pair FTS5 syncs with [[databases/sqlite-wal]] and compute",
        "optional embeddings outside the SQLite write transaction.",
        "",
        "---",
        "kovara: path=databases/sqlite-fts5.md | scope=global | votes=+2/-0",
        "adjacent: databases/hybrid-rrf.md, databases/sqlite-wal.md",
        "relations: out=[depends_on->databases/sqlite-wal.md]",
      ].join("\n"),
      title: "Read only the section you need, even from an abbreviated stem",
      desc: "Codex omitted the folder prefix and requested only the Concurrency section. Kovara resolved the unambiguous stem, sliced the exact heading lines, and attached a compact 3-line graph/sibling footer.",
      signals: [
        ["STEM RESOLVER", "sqlite-fts5 → databases/sqlite-fts5.md"],
        ["TOKEN SAVED", "14 lines instead of full file"],
        ["OUTLINE MODE", "read_kb(path, outline=true)"],
        ["TRUST BANNERS", "Auto-warns if superseded/disputed"],
      ],
    },
    vote: {
      harness: "HARNESS: OPENCODE → KOVARA-CLI",
      latency: "6ms · FRONTMATTER + LEDGER",
      badge: "FEEDBACK LOOP",
      command: 'kovara-cli vote down kovara/legacy-roots-idea --by opencode --reason "MCP roots deprecated"',
      output: [
        "Voted down kovara/legacy-roots-idea.md -> +0/-2 [needs-review]",
        "",
        "• Frontmatter updated (content updated_at preserved)",
        "• Appended event to ~/.kovara/votes.jsonl",
        "• Ranking multiplier lowered: 1.00 → 0.72",
        "• Flagged NEEDS_REVIEW for /maintaining-kovara audit",
      ].join("\n"),
      title: "Downvotes carry reasons and never silently destroy notes",
      desc: "When an agent hits stale advice in practice, it records a concrete downvote reason. The note drops gracefully in ranking, displays a caution banner in read_kb, and queues cleanly for human-triggered maintenance.",
      signals: [
        ["CONTENT TIMESTAMP", "updated_at untouched"],
        ["UPVOTE EFFECT", "Refreshes verified_at only"],
        ["AUDIT TRAIL", "~/.kovara/votes.jsonl"],
        ["RANK FLOOR", "Bayesian dampened [0.45..1.45]"],
      ],
    },
    move: {
      harness: "HARNESS: ANTIGRAVITY → KOVARA-CLI",
      latency: "9ms · ATOMIC LOCK + BACKLINK REWRITE",
      badge: "LINK INTEGRITY",
      command: "kovara-cli mv tooling/uv-workflow.md python/uv-workflow.md --json",
      output: JSON.stringify(
        {
          moved_to: "python/uv-workflow.md",
          rewritten_backlinks: ["preferences/git-commits.md"],
          migrated_votes: 2,
        },
        null,
        2
      ),
      title: "Reorganize folders organically without breaking a single link",
      desc: "Moving a note rewrites incoming frontmatter relations, inline [[wikilinks]], outgoing relative ./ links inside the moved file itself, and historical entries in votes.jsonl—all under an inter-process flock.",
      signals: [
        ["INCOMING REWRITE", "[[tooling/uv-workflow]] updated"],
        ["OUTGOING REWRITE", "Relative ./ and ../ recomputed"],
        ["CODE BLOCKS", "Fenced & inline code untouched"],
        ["VOTE MIGRATION", "2 ledger entries remapped"],
      ],
    },
  };

  const simCmdEl = document.getElementById("sim-command");
  const simOutEl = document.getElementById("sim-output");
  const simHarnessEl = document.getElementById("sim-harness-tag");
  const simLatEl = document.getElementById("sim-latency");
  const simBadgeEl = document.getElementById("sim-step-badge");
  const simTitleEl = document.getElementById("sim-note-title");
  const simDescEl = document.getElementById("sim-note-desc");
  const simSignalsEl = document.getElementById("sim-signals");

  let typeTimer = null;

  function renderScenario(key) {
    const s = SCENARIOS[key];
    if (!s) return;
    if (typeTimer) clearInterval(typeTimer);

    if (simHarnessEl) simHarnessEl.textContent = s.harness;
    if (simLatEl) simLatEl.textContent = s.latency;
    if (simBadgeEl) simBadgeEl.textContent = s.badge;
    if (simTitleEl) simTitleEl.textContent = s.title;
    if (simDescEl) simDescEl.textContent = s.desc;
    if (simSignalsEl) {
      simSignalsEl.innerHTML = s.signals
        .map(
          ([k, v]) =>
            `<div class="sim-sig-row"><span class="sim-sig-k">${k}</span><span class="sim-sig-v">${v}</span></div>`
        )
        .join("");
    }

    if (reducedMotion) {
      if (simCmdEl) simCmdEl.textContent = s.command;
      if (simOutEl) {
        simOutEl.style.opacity = "1";
        simOutEl.textContent = s.output;
      }
      return;
    }

    if (simCmdEl) simCmdEl.textContent = "";
    if (simOutEl) {
      simOutEl.style.opacity = "0.25";
      simOutEl.textContent = "";
    }

    let idx = 0;
    typeTimer = setInterval(() => {
      idx += 3;
      if (simCmdEl) simCmdEl.textContent = s.command.slice(0, idx);
      if (idx >= s.command.length) {
        clearInterval(typeTimer);
        typeTimer = null;
        if (simOutEl) {
          simOutEl.textContent = s.output;
          simOutEl.style.opacity = "1";
        }
      }
    }, 18);
  }

  document.querySelectorAll(".sim-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".sim-tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      const key = tab.getAttribute("data-sim");
      if (key) renderScenario(key);
    });
  });

  renderScenario("search");

  // ---------------------------------------------------------------------------
  // 6. Hero Dynamic Multi-Harness Knowledge Graph Canvas
  // ---------------------------------------------------------------------------
  const canvas = document.getElementById("hero-canvas");
  const tooltip = document.getElementById("canvas-tooltip");
  const pulseStatus = document.getElementById("pulse-status");

  if (canvas) {
    const ctx = canvas.getContext("2d");
    let activeRepoFilter = "all"; // all | kovara | other

    document.querySelectorAll(".stage-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.querySelectorAll(".stage-chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        activeRepoFilter = chip.getAttribute("data-repo") || "all";
      });
    });

    const HARNESSES = [
      { id: "h-claude", label: "CLAUDE CODE", nx: 0.14, ny: 0.11 },
      { id: "h-codex", label: "CODEX", nx: 0.38, ny: 0.11 },
      { id: "h-opencode", label: "OPENCODE", nx: 0.62, ny: 0.11 },
      { id: "h-agy", label: "ANTIGRAVITY", nx: 0.86, ny: 0.11 },
    ];

    const NODES = [
      {
        id: "databases/sqlite-fts5.md",
        label: "SQLite FTS5 BM25",
        cluster: "DATABASES",
        scope: "global",
        votes: "+2/-0",
        summary: "Weight title & path higher than body; 1-hop graph boost.",
        nx: 0.33,
        ny: 0.48,
        r: 9,
      },
      {
        id: "databases/sqlite-wal.md",
        label: "SQLite WAL",
        cluster: "DATABASES",
        scope: "global",
        votes: "+1/-0",
        summary: "Set busy_timeout before WAL for concurrent harnesses.",
        nx: 0.21,
        ny: 0.37,
        r: 7.5,
      },
      {
        id: "databases/hybrid-rrf.md",
        label: "Hybrid RRF",
        cluster: "DATABASES",
        scope: "global",
        votes: "+1/-0",
        summary: "Optional Ollama/fastembed cosine fused with BM25.",
        nx: 0.39,
        ny: 0.35,
        r: 7.5,
      },
      {
        id: "preferences/git-commits.md",
        label: "Semantic Commits",
        cluster: "PREFERENCES",
        scope: "global",
        votes: "+3/-0",
        summary: "Pinned user preference: small conventional commits.",
        nx: 0.24,
        ny: 0.77,
        r: 8.5,
      },
      {
        id: "tooling/uv-workflow.md",
        label: "uv Workflow",
        cluster: "PREFERENCES",
        scope: "global",
        votes: "+2/-0",
        summary: "Prefer uv sync and uv run across Python repos.",
        nx: 0.4,
        ny: 0.75,
        r: 7.5,
      },
      {
        id: "kovara/mcp-tool-surface.md",
        label: "Two-Tool MCP",
        cluster: "KOVARA",
        scope: "project",
        repo: "kovara",
        votes: "+2/-0",
        summary: "Expose strictly search_kb + read_kb to save context.",
        nx: 0.67,
        ny: 0.49,
        r: 9,
      },
      {
        id: "kovara/marketplace-bundle.md",
        label: "Plugin Bundle",
        cluster: "KOVARA",
        scope: "project",
        repo: "kovara",
        votes: "+1/-0",
        summary: "Portable plugins/kovara/ layout for all marketplaces.",
        nx: 0.81,
        ny: 0.42,
        r: 7.5,
      },
      {
        id: "kovara/legacy-roots-idea.md",
        label: "MCP Roots [Review]",
        cluster: "KOVARA",
        scope: "project",
        repo: "kovara",
        review: true,
        votes: "+0/-2",
        summary: "Superseded: pass explicit cwd instead of MCP roots.",
        nx: 0.76,
        ny: 0.67,
        r: 7.5,
      },
    ];

    const EDGES = [
      { source: "databases/sqlite-fts5.md", target: "databases/sqlite-wal.md", type: "depends_on" },
      { source: "databases/sqlite-fts5.md", target: "databases/hybrid-rrf.md", type: "related" },
      { source: "databases/hybrid-rrf.md", target: "databases/sqlite-fts5.md", type: "depends_on" },
      { source: "kovara/mcp-tool-surface.md", target: "databases/sqlite-fts5.md", type: "depends_on" },
      { source: "kovara/marketplace-bundle.md", target: "kovara/mcp-tool-surface.md", type: "part_of" },
      { source: "kovara/mcp-tool-surface.md", target: "kovara/legacy-roots-idea.md", type: "supersedes" },
      { source: "preferences/git-commits.md", target: "tooling/uv-workflow.md", type: "related" },
      { source: "tooling/uv-workflow.md", target: "databases/sqlite-fts5.md", type: "related" },
    ];

    // Runtime mutable positions
    const simNodes = NODES.map((n, i) => ({
      ...n,
      x: 0,
      y: 0,
      ox: 0,
      oy: 0,
      phase: i * 0.9,
      flash: 0,
    }));
    const nodeById = new Map(simNodes.map((n) => [n.id, n]));

    const pulses = [];
    let hoveredNode = null;
    let draggingNode = null;
    let pointer = { x: -999, y: -999 };
    let width = 640;
    let height = 520;
    let time = 0;

    function layoutBase() {
      const rect = canvas.getBoundingClientRect();
      width = rect.width || 640;
      height = rect.height || 520;
      for (const n of simNodes) {
        n.ox = n.nx * width;
        n.oy = n.ny * height;
        if (n.x === 0 && n.y === 0) {
          n.x = n.ox;
          n.y = n.oy;
        }
      }
    }

    function isNodeVisibleInScope(n) {
      if (activeRepoFilter === "all") return true;
      if (n.scope === "global") return true;
      return activeRepoFilter === "kovara";
    }

    function spawnPulse() {
      const eligible = simNodes.filter(isNodeVisibleInScope);
      if (eligible.length === 0) return;
      const harness = HARNESSES[Math.floor(Math.random() * HARNESSES.length)];
      const target = eligible[Math.floor(Math.random() * eligible.length)];
      const ops = ["search_kb", "read_kb", "vote up", "relations"];
      const op = ops[Math.floor(Math.random() * ops.length)];
      pulses.push({
        hx: harness.nx * width,
        hy: harness.ny * height + 14,
        harnessLabel: harness.label,
        target,
        op,
        t: 0,
        speed: 0.014 + Math.random() * 0.008,
      });
      if (pulseStatus && !hoveredNode) {
        pulseStatus.textContent = `${harness.label} → ${op}(${target.id.split("/").pop()})`;
      }
    }

    function getColors() {
      const dark = root.getAttribute("data-theme") === "dark";
      return dark
        ? {
            sheet: "#13161B",
            gridMinor: "rgba(236,239,243,0.032)",
            gridMajor: "rgba(236,239,243,0.08)",
            text: "#ECEFF3",
            muted: "#9BA5B2",
            global: "#6096FF",
            project: "#3EC4AE",
            warn: "#E5A43B",
            danger: "#F05D54",
            edge: "rgba(164,174,186,0.34)",
            hullFill: "rgba(96,150,255,0.045)",
            hullStroke: "rgba(164,174,186,0.22)",
            stationBg: "#1A1E25",
            stationBorder: "#39424E",
          }
        : {
            sheet: "#FAFBFA",
            gridMinor: "rgba(17,19,21,0.038)",
            gridMajor: "rgba(17,19,21,0.085)",
            text: "#111315",
            muted: "#5C646D",
            global: "#1144AA",
            project: "#0D6E5E",
            warn: "#9F5B00",
            danger: "#C8281E",
            edge: "rgba(66,72,79,0.32)",
            hullFill: "rgba(17,68,170,0.032)",
            hullStroke: "rgba(105,112,120,0.28)",
            stationBg: "#F1F2EF",
            stationBorder: "#A7AEA6",
          };
    }

    function drawHull(members, pad, fill, stroke, label, labelColor) {
      if (members.length === 0) return;
      ctx.save();
      ctx.fillStyle = fill;
      ctx.strokeStyle = stroke;
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);

      let minX = Infinity,
        maxX = -Infinity,
        minY = Infinity,
        maxY = -Infinity;
      for (const m of members) {
        if (m.x < minX) minX = m.x;
        if (m.x > maxX) maxX = m.x;
        if (m.y < minY) minY = m.y;
        if (m.y > maxY) maxY = m.y;
      }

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

      ctx.font = '600 9.5px "JetBrains Mono", monospace';
      ctx.fillStyle = labelColor;
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      ctx.fillText(
        `${label} · 0${members.length}`,
        (minX + maxX) / 2,
        minY - pad - 5
      );
      ctx.restore();
    }

    function drawFrame() {
      const dpr = window.devicePixelRatio || 1;
      const rect = canvas.getBoundingClientRect();
      if (Math.abs(rect.width - width) > 2 || Math.abs(rect.height - height) > 2) {
        layoutBase();
      }
      if (canvas.width !== Math.floor(width * dpr) || canvas.height !== Math.floor(height * dpr)) {
        canvas.width = Math.floor(width * dpr);
        canvas.height = Math.floor(height * dpr);
      }

      const c = getColors();
      time += reducedMotion ? 0 : 0.016;

      // Subtle living drift + spring back to anchor
      for (const n of simNodes) {
        if (draggingNode === n) continue;
        const driftX = reducedMotion ? 0 : Math.cos(time * 0.7 + n.phase) * 5.5;
        const driftY = reducedMotion ? 0 : Math.sin(time * 0.6 + n.phase * 1.3) * 4.5;
        n.x += (n.ox + driftX - n.x) * 0.08;
        n.y += (n.oy + driftY - n.y) * 0.08;
        n.flash = Math.max(0, n.flash - 0.025);
      }

      // Spawn periodic signal pulses
      if (!reducedMotion && Math.random() < 0.025 && pulses.length < 4) {
        spawnPulse();
      }

      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.fillStyle = c.sheet;
      ctx.fillRect(0, 0, width, height);

      // Architectural drafting grid
      ctx.beginPath();
      ctx.strokeStyle = c.gridMinor;
      ctx.lineWidth = 1;
      for (let x = 0; x <= width; x += 36) {
        ctx.moveTo(x, 0);
        ctx.lineTo(x, height);
      }
      for (let y = 0; y <= height; y += 36) {
        ctx.moveTo(0, y);
        ctx.lineTo(width, y);
      }
      ctx.stroke();

      ctx.beginPath();
      ctx.strokeStyle = c.gridMajor;
      for (let x = 0; x <= width; x += 144) {
        ctx.moveTo(x, 0);
        ctx.lineTo(x, height);
      }
      for (let y = 0; y <= height; y += 144) {
        ctx.moveTo(0, y);
        ctx.lineTo(width, y);
      }
      ctx.stroke();

      // Draw directory hulls
      const clusters = new Map();
      for (const n of simNodes) {
        const arr = clusters.get(n.cluster) || [];
        arr.push(n);
        clusters.set(n.cluster, arr);
      }
      for (const [name, members] of clusters.entries()) {
        const dimHull = name === "KOVARA" && activeRepoFilter === "other";
        ctx.save();
        ctx.globalAlpha = dimHull ? 0.22 : 1;
        drawHull(
          members,
          30,
          c.hullFill,
          c.hullStroke,
          name,
          name === "KOVARA" ? c.project : c.muted
        );
        ctx.restore();
      }

      // Draw harness top stations & quiet conduit guide lines
      ctx.save();
      ctx.font = '600 9.5px "JetBrains Mono", monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      for (const h of HARNESSES) {
        const hx = h.nx * width;
        const hy = h.ny * height;
        const bw = ctx.measureText(h.label).width + 18;
        ctx.fillStyle = c.stationBg;
        ctx.strokeStyle = c.stationBorder;
        ctx.lineWidth = 1;
        ctx.fillRect(hx - bw / 2, hy - 12, bw, 24);
        ctx.strokeRect(hx - bw / 2, hy - 12, bw, 24);
        ctx.fillStyle = c.text;
        ctx.fillText(h.label, hx, hy + 0.5);
      }
      ctx.restore();

      // Determine hover neighborhood
      const nbrs = new Set();
      if (hoveredNode) {
        nbrs.add(hoveredNode.id);
        for (const e of EDGES) {
          if (e.source === hoveredNode.id) nbrs.add(e.target);
          if (e.target === hoveredNode.id) nbrs.add(e.source);
        }
      }

      // Draw semantic relation edges
      for (const e of EDGES) {
        const a = nodeById.get(e.source);
        const b = nodeById.get(e.target);
        if (!a || !b) continue;
        const scoped = isNodeVisibleInScope(a) && isNodeVisibleInScope(b);
        const focusEdge = !hoveredNode || e.source === hoveredNode.id || e.target === hoveredNode.id;

        ctx.save();
        ctx.globalAlpha = !scoped ? 0.12 : focusEdge ? 1 : 0.16;
        let stroke = c.edge;
        ctx.lineWidth = hoveredNode && focusEdge ? 1.8 : 1.15;
        if (e.type === "depends_on") stroke = c.global;
        else if (e.type === "supersedes") {
          stroke = c.warn;
          ctx.setLineDash([5, 3]);
        }
        ctx.strokeStyle = stroke;

        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.max(1, Math.hypot(dx, dy));
        const cpx = (a.x + b.x) / 2 - (dy / dist) * 16;
        const cpy = (a.y + b.y) / 2 + (dx / dist) * 16;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.quadraticCurveTo(cpx, cpy, b.x, b.y);
        ctx.stroke();
        ctx.setLineDash([]);

        // Arrowhead
        const ang = Math.atan2(b.y - cpy, b.x - cpx);
        const tx = b.x - Math.cos(ang) * (b.r + 5);
        const ty = b.y - Math.sin(ang) * (b.r + 5);
        ctx.fillStyle = stroke;
        ctx.beginPath();
        ctx.moveTo(tx, ty);
        ctx.lineTo(tx - Math.cos(ang - 0.35) * 6, ty - Math.sin(ang - 0.35) * 6);
        ctx.lineTo(tx - Math.cos(ang + 0.35) * 6, ty - Math.sin(ang + 0.35) * 6);
        ctx.closePath();
        ctx.fill();
        ctx.restore();
      }

      // Draw live harness -> archive signal pulses
      for (let i = pulses.length - 1; i >= 0; i--) {
        const p = pulses[i];
        p.t += p.speed;
        const sx = p.hx;
        const sy = p.hy;
        const ex = p.target.x;
        const ey = p.target.y;
        const cpx = (sx + ex) / 2;
        const cpy = sy + (ey - sy) * 0.35;

        const col = p.target.scope === "project" ? c.project : c.global;
        ctx.save();
        ctx.strokeStyle = col;
        ctx.globalAlpha = Math.sin(Math.min(1, p.t) * Math.PI) * 0.35;
        ctx.lineWidth = 1.25;
        ctx.beginPath();
        ctx.moveTo(sx, sy);
        ctx.quadraticCurveTo(cpx, cpy, ex, ey);
        ctx.stroke();

        // Moving crisp square pulse packet along Bezier curve
        const u = Math.min(1, p.t);
        const px = (1 - u) * (1 - u) * sx + 2 * (1 - u) * u * cpx + u * u * ex;
        const py = (1 - u) * (1 - u) * sy + 2 * (1 - u) * u * cpy + u * u * ey;
        ctx.globalAlpha = 1;
        ctx.fillStyle = col;
        ctx.fillRect(px - 3, py - 3, 6, 6);
        ctx.restore();

        if (p.t >= 1) {
          p.target.flash = 1;
          pulses.splice(i, 1);
        }
      }

      // Draw nodes
      for (const n of simNodes) {
        const visible = isNodeVisibleInScope(n);
        const dimmed = !visible || (hoveredNode && !nbrs.has(n.id));
        const isFocus = hoveredNode === n;

        ctx.save();
        ctx.globalAlpha = dimmed ? 0.18 : 1;

        // Arrival flash ring
        if (n.flash > 0.02) {
          ctx.beginPath();
          ctx.arc(n.x, n.y, n.r + 4 + (1 - n.flash) * 14, 0, Math.PI * 2);
          ctx.strokeStyle = n.scope === "project" ? c.project : c.global;
          ctx.globalAlpha = n.flash * 0.55;
          ctx.lineWidth = 1.5;
          ctx.stroke();
          ctx.globalAlpha = dimmed ? 0.18 : 1;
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
          ctx.lineWidth = 1.5;
          ctx.stroke();
          ctx.setLineDash([]);
        } else if (isFocus) {
          ctx.beginPath();
          ctx.arc(n.x, n.y, n.r + 4.5, 0, Math.PI * 2);
          ctx.strokeStyle = c.global;
          ctx.lineWidth = 1.5;
          ctx.stroke();
        }

        // Crisp node label
        ctx.font = `${isFocus ? "600" : "500"} 11px "Schibsted Grotesk", sans-serif`;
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
      requestAnimationFrame(drawFrame);
    }

    function hitNode(x, y) {
      for (let i = simNodes.length - 1; i >= 0; i--) {
        const n = simNodes[i];
        if (Math.hypot(x - n.x, y - n.y) <= n.r + 9) return n;
      }
      return null;
    }

    canvas.addEventListener("pointermove", (e) => {
      const rect = canvas.getBoundingClientRect();
      pointer.x = e.clientX - rect.left;
      pointer.y = e.clientY - rect.top;
      if (draggingNode) {
        draggingNode.x = pointer.x;
        draggingNode.y = pointer.y;
        draggingNode.ox = pointer.x;
        draggingNode.oy = pointer.y;
        return;
      }
      hoveredNode = hitNode(pointer.x, pointer.y);
      if (hoveredNode && tooltip) {
        tooltip.hidden = false;
        const left = Math.min(width - 260, Math.max(12, hoveredNode.x + 14));
        const top = Math.min(height - 110, Math.max(46, hoveredNode.y - 24));
        tooltip.style.left = `${left}px`;
        tooltip.style.top = `${top}px`;
        tooltip.innerHTML =
          `<div class="mono" style="font-size:10px;color:var(--ink-muted)">${hoveredNode.id}</div>` +
          `<div style="font-weight:600;margin:3px 0">${hoveredNode.label}</div>` +
          `<div style="color:var(--ink-secondary);line-height:1.4;margin-bottom:6px">${hoveredNode.summary}</div>` +
          `<div class="mono" style="font-size:10px;display:flex;justify-content:space-between;border-top:1px solid var(--rule);padding-top:5px">` +
          `<span>${hoveredNode.scope === "project" ? "◆ PROJECT" : "● GLOBAL"}</span><span>${hoveredNode.votes}</span></div>`;
        if (pulseStatus) pulseStatus.textContent = `INSPECTING ${hoveredNode.id}`;
      } else if (tooltip) {
        tooltip.hidden = true;
      }
    });

    canvas.addEventListener("pointerdown", (e) => {
      const rect = canvas.getBoundingClientRect();
      const hit = hitNode(e.clientX - rect.left, e.clientY - rect.top);
      if (hit) draggingNode = hit;
    });

    window.addEventListener("pointerup", () => {
      draggingNode = null;
    });

    canvas.addEventListener("pointerleave", () => {
      hoveredNode = null;
      if (tooltip) tooltip.hidden = true;
    });

    layoutBase();
    if (!reducedMotion) spawnPulse();
    requestAnimationFrame(drawFrame);
  }
})();
