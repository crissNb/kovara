import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { DocView } from "./components/DocView";
import { GraphView } from "./components/GraphView";
import { LintView } from "./components/LintView";
import { NewDocModal } from "./components/NewDocModal";
import { SearchModal } from "./components/SearchModal";
import { SidebarTree } from "./components/SidebarTree";
import { useVaultChanges } from "./lib/useVaultChanges";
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
  const selectedRef = useRef<string | null>(null);
  const [detail, setDetail] = useState<DocDetailPayload | null>(null);
  const [gone, setGone] = useState(false);
  const [revision, setRevision] = useState(0); // counts reloads, for views that load their own data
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

  // Unsaved text of the open note, which nothing may discard without asking
  const dirtyRef = useRef(false);
  const onDirtyChange = useCallback((dirty: boolean) => {
    dirtyRef.current = dirty;
  }, []);
  const mayLeave = useCallback(() => {
    if (!dirtyRef.current) return true;
    if (!window.confirm("Discard your unsaved changes?")) return false;
    dirtyRef.current = false;
    return true;
  }, []);
  useEffect(() => {
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (dirtyRef.current) e.preventDefault();
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, []);

  const loadDoc = useCallback(async (path: string | null) => {
    selectedRef.current = path;
    setSelectedPath(path);
    if (!path) {
      setDetail(null);
      return;
    }
    try {
      const payload = await api.getDoc(path);
      setDetail(payload);
      setGone(false);
      setTrail((prev) => {
        const next = prev.filter((p) => p !== payload.doc.path);
        return [...next.slice(-5), payload.doc.path];
      });
      setError(null);
    } catch (err) {
      if (dirtyRef.current) {
        setGone(err instanceof ApiError && err.status === 404);
        return;
      }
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
        setRevision((n) => n + 1);

        const targetPath = selectOverride !== undefined ? selectOverride : selectedRef.current;
        const exists = docsList.some((d) => d.path === targetPath);
        await loadDoc(exists || dirtyRef.current ? targetPath : firstDocPath(vaultTree));
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to reach Kovara API");
      } finally {
        setLoading(false);
      }
    },
    [loadDoc]
  );

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);
  useVaultChanges(refreshAll);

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
      if (path !== selectedRef.current && !mayLeave()) return;
      setTab("notes");
      void loadDoc(path);
    },
    [loadDoc, mayLeave]
  );

  const openTab = (next: Tab) => {
    if (next === tab || !mayLeave()) return;
    setTab(next);
  };

  const existingDirs = useMemo(() => collectDirectories(tree), [tree]);
  const tags = useMemo(
    () => [...new Set(allDocs.flatMap((d) => d.tags.map((t) => t.toLowerCase())))].sort(),
    [allDocs]
  );
  const repositories = useMemo(
    () => [...new Set(allDocs.flatMap((d) => d.origin_repo ?? []))].sort(),
    [allDocs]
  );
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
            onClick={() => openTab("notes")}
          >
            <span className="tab-num">01</span>
            NOTES
          </button>
          <button
            type="button"
            className={`view-tab ${tab === "graph" ? "active" : ""}`}
            onClick={() => openTab("graph")}
          >
            <span className="tab-num">02</span>
            GRAPH
          </button>
          <button
            type="button"
            className={`view-tab ${tab === "health" ? "active" : ""}`}
            onClick={() => openTab("health")}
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
                onSelect={openNote}
              />
            )}
            {detail ? (
              <DocView
                key={detail.doc.path}
                detail={detail}
                allDocs={allDocs}
                trail={trail}
                gitEnabled={info?.git_enabled ?? false}
                gone={gone}
                onDirtyChange={onDirtyChange}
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

        {tab === "graph" && <GraphView
            theme={theme}
            revision={revision}
            load={api.getGraph}
            onOpenDoc={openNote}
          />}

        {tab === "health" && (
          <LintView
            issues={lintIssues}
            onOpenDoc={openNote}
            onRefresh={refreshAll}
          />
        )}
      </main>

      {searchOpen && (
        <SearchModal
          directories={existingDirs}
          tags={tags}
          onClose={() => setSearchOpen(false)}
          onSelect={openNote}
        />
      )}

      {newOpen && (
        <NewDocModal
          existingDirs={existingDirs}
          repositories={repositories}
          onClose={() => setNewOpen(false)}
          onCreated={(p) => {
            const leaves = mayLeave();
            if (leaves) setTab("notes");
            void refreshAll(leaves ? p : undefined);
          }}
        />
      )}
    </div>
  );
}
