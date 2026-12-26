import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api";
import { DocView } from "./components/DocView";
import { GraphView } from "./components/GraphView";
import { LintView } from "./components/LintView";
import { NewDocModal } from "./components/NewDocModal";
import { SearchModal } from "./components/SearchModal";
import { SidebarTree } from "./components/SidebarTree";
import type {
  DocDetailPayload,
  DocListItem,
  LintIssue,
  TreeNode,
  VaultInfo,
} from "./types";

type Tab = "notes" | "graph" | "health";

function collectDirectories(node: TreeNode | null): string[] {
  if (!node) return [];
  const dirs: string[] = [];
  const walk = (n: TreeNode) => {
    if (n.kind === "directory" && n.path) {
      dirs.push(n.path);
    }
    for (const c of n.children) walk(c);
  };
  walk(node);
  return dirs.sort();
}

function firstDocPath(node: TreeNode | null): string | null {
  if (!node) return null;
  if (node.kind === "doc") return node.path;
  for (const child of node.children) {
    const found = firstDocPath(child);
    if (found) return found;
  }
  return null;
}

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

function KovaraMark() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 16 16"
      fill="none"
      aria-hidden="true"
      style={{ display: "block", flexShrink: 0 }}
    >
      <path
        d="M10.5 1.5H1.5V14.5H14.5V5.5"
        stroke="currentColor"
        strokeWidth="1.25"
      />
      <line
        x1="5.2"
        y1="10.8"
        x2="12.2"
        y2="3.8"
        stroke="var(--accent)"
        strokeWidth="1.25"
      />
      <circle cx="5.2" cy="10.8" r="1.75" fill="currentColor" />
      <circle cx="12.2" cy="3.8" r="1.85" fill="var(--accent)" />
    </svg>
  );
}

export function App() {
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = window.localStorage.getItem("kovara-theme");
    return saved === "dark" ? "dark" : "light";
  });
  const [tab, setTab] = useState<Tab>("notes");
  const [info, setInfo] = useState<VaultInfo | null>(null);
  const [tree, setTree] = useState<TreeNode | null>(null);
  const [allDocs, setAllDocs] = useState<DocListItem[]>([]);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [detail, setDetail] = useState<DocDetailPayload | null>(null);
  const [trail, setTrail] = useState<string[]>([]);
  const [lintIssues, setLintIssues] = useState<LintIssue[]>([]);
  const [searchOpen, setSearchOpen] = useState(false);
  const [newOpen, setNewOpen] = useState(false);
  const [showLeft, setShowLeft] = useState(true);
  const [showRight, setShowRight] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    window.localStorage.setItem("kovara-theme", theme);
  }, [theme]);

  const loadDoc = useCallback(async (path: string | null) => {
    if (!path) {
      setSelectedPath(null);
      setDetail(null);
      return;
    }
    setSelectedPath(path);
    try {
      const payload = await api.getDoc(path);
      setDetail(payload);
      setTrail((prev) => {
        const next = prev.filter((p) => p !== payload.doc.path);
        return [...next.slice(-5), payload.doc.path];
      });
      setError(null);
    } catch (err) {
      setDetail(null);
      setError(err instanceof Error ? err.message : "Failed to load note");
    }
  }, []);

  const refreshAll = useCallback(
    async (selectOverride?: string | null) => {
      try {
        const [vaultInfo, vaultTree, docsList, issues] = await Promise.all([
          api.getInfo(),
          api.getTree(),
          api.listDocs(),
          api.getLint(),
        ]);
        setInfo(vaultInfo);
        setTree(vaultTree);
        setAllDocs(docsList);
        setLintIssues(issues);

        const targetPath =
          selectOverride !== undefined
            ? selectOverride
            : selectedPath ?? firstDocPath(vaultTree);

        if (targetPath && docsList.some((d) => d.path === targetPath)) {
          await loadDoc(targetPath);
        } else {
          const fallback = firstDocPath(vaultTree);
          await loadDoc(fallback);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to reach Kovara API");
      } finally {
        setLoading(false);
      }
    },
    [loadDoc, selectedPath]
  );

  useEffect(() => {
    void refreshAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Global keyboard shortcuts: Cmd+K search, [ left rail, ] right rail
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearchOpen((v) => !v);
        return;
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "[" && tab === "notes") {
        setShowLeft((v) => !v);
      } else if (e.key === "]" && tab === "notes") {
        setShowRight((v) => !v);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [tab]);

  const openNote = useCallback(
    (path: string) => {
      setTab("notes");
      void loadDoc(path);
    },
    [loadDoc]
  );

  const existingDirs = useMemo(() => collectDirectories(tree), [tree]);
  const errorCount = lintIssues.filter((i) => i.severity === "error").length;
  const warnCount = lintIssues.filter((i) => i.severity === "warning").length;
  const notableIssues = errorCount + warnCount;

  return (
    <div className="app-shell">
      <header className="masthead">
        <div className="masthead-brand" title={info?.vault_dir}>
          <span className="brand-lockup">
            <KovaraMark />
            <span className="brand-name">KOVARA</span>
          </span>
          {info && (
            <span className="vault-metric">
              {pad2(info.doc_count)}N · {pad2(info.dir_count)}D
            </span>
          )}
        </div>

        <nav className="masthead-nav" aria-label="Archive views">
          <button
            type="button"
            className={`view-tab ${tab === "notes" ? "active" : ""}`}
            onClick={() => setTab("notes")}
          >
            <span className="tab-num">01</span>
            NOTES
          </button>
          <button
            type="button"
            className={`view-tab ${tab === "graph" ? "active" : ""}`}
            onClick={() => setTab("graph")}
          >
            <span className="tab-num">02</span>
            GRAPH
          </button>
          <button
            type="button"
            className={`view-tab ${tab === "health" ? "active" : ""}`}
            onClick={() => setTab("health")}
          >
            <span className="tab-num">03</span>
            HEALTH
            {notableIssues > 0 && (
              <span className={`tab-issue-count ${errorCount > 0 ? "error" : ""}`}>
                {notableIssues}
              </span>
            )}
          </button>
        </nav>

        <div className="masthead-spacer" />

        <div className="masthead-actions">
          <button
            type="button"
            className="cmd-trigger"
            onClick={() => setSearchOpen(true)}
          >
            <span>/ SEARCH...</span>
            <span className="kbd-hint">⌘K</span>
          </button>
          <button
            type="button"
            className="masthead-new"
            onClick={() => setNewOpen(true)}
          >
            + NEW
          </button>
          <button
            type="button"
            className="theme-cell"
            title={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
            onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
          >
            <span>◐</span>
            <span>{theme === "light" ? "DARK" : "LIGHT"}</span>
          </button>
        </div>
      </header>

      <main className="workspace">
        {tab === "notes" && (
          <>
            {showLeft && (
              <SidebarTree
                tree={tree}
                loading={loading}
                selectedPath={selectedPath}
                onSelect={(p) => void loadDoc(p)}
              />
            )}
            {detail ? (
              <DocView
                detail={detail}
                allDocs={allDocs}
                trail={trail}
                showLeft={showLeft}
                showRight={showRight}
                onToggleLeft={() => setShowLeft((v) => !v)}
                onToggleRight={() => setShowRight((v) => !v)}
                onNavigate={openNote}
                onRefresh={refreshAll}
              />
            ) : loading ? (
              <div className="empty-state">
                <p className="mono">LOADING ARCHIVE...</p>
              </div>
            ) : (
              <div className="empty-state">
                <h2>{error ? "READ ERROR" : "00 NOTES IN ARCHIVE"}</h2>
                <p>
                  {error ||
                    "Markdown notes live in your local Kovara vault. Directories are created on demand as notes are stored."}
                </p>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => setNewOpen(true)}
                >
                  + CREATE FIRST NOTE
                </button>
              </div>
            )}
          </>
        )}

        {tab === "graph" && <GraphView theme={theme} onOpenDoc={openNote} />}

        {tab === "health" && (
          <LintView
            issues={lintIssues}
            onOpenDoc={openNote}
            onRefresh={() => void refreshAll()}
          />
        )}
      </main>

      <SearchModal
        open={searchOpen}
        onClose={() => setSearchOpen(false)}
        onSelect={openNote}
      />

      <NewDocModal
        open={newOpen}
        existingDirs={existingDirs}
        onClose={() => setNewOpen(false)}
        onCreated={(p) => {
          setTab("notes");
          void refreshAll(p);
        }}
      />
    </div>
  );
}
