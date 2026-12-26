import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  BookOpen,
  Moon,
  Network,
  Plus,
  Search,
  Sun,
} from "lucide-react";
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
  const [lintIssues, setLintIssues] = useState<LintIssue[]>([]);
  const [searchOpen, setSearchOpen] = useState(false);
  const [newOpen, setNewOpen] = useState(false);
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

  // Global Cmd+K / Ctrl+K shortcut for search
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearchOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const openNote = useCallback(
    (path: string) => {
      setTab("notes");
      void loadDoc(path);
    },
    [loadDoc]
  );

  const existingDirs = useMemo(() => collectDirectories(tree), [tree]);
  const hasErrors = lintIssues.some((i) => i.severity === "error");
  const hasWarnings = lintIssues.some((i) => i.severity === "warning");

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-left">
          <span className="wordmark">kovara</span>
          {info && (
            <span className="vault-counter" title={info.vault_dir}>
              {info.doc_count} {info.doc_count === 1 ? "note" : "notes"}
              {info.dir_count > 0 ? ` · ${info.dir_count} dirs` : ""}
            </span>
          )}
        </div>

        <nav className="nav-segmented" aria-label="Workspace views">
          <button
            type="button"
            className={`nav-tab ${tab === "notes" ? "active" : ""}`}
            onClick={() => setTab("notes")}
          >
            <BookOpen size={13} strokeWidth={1.75} />
            Notes
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === "graph" ? "active" : ""}`}
            onClick={() => setTab("graph")}
          >
            <Network size={13} strokeWidth={1.75} />
            Graph
          </button>
          <button
            type="button"
            className={`nav-tab ${tab === "health" ? "active" : ""}`}
            onClick={() => setTab("health")}
          >
            <Activity size={13} strokeWidth={1.75} />
            Health
            {(hasErrors || hasWarnings) && (
              <span className={`health-dot ${hasErrors ? "error" : ""}`} />
            )}
          </button>
        </nav>

        <div className="topbar-right">
          <button
            type="button"
            className="btn"
            onClick={() => setSearchOpen(true)}
          >
            <Search size={13} />
            Search
            <span className="kbd">⌘K</span>
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => setNewOpen(true)}
          >
            <Plus size={13} />
            New
          </button>
          <button
            type="button"
            className="btn btn-icon"
            title={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
            onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
          >
            {theme === "light" ? <Moon size={13} /> : <Sun size={13} />}
          </button>
        </div>
      </header>

      <main className="workspace">
        {tab === "notes" && (
          <>
            <SidebarTree
              tree={tree}
              loading={loading}
              selectedPath={selectedPath}
              onSelect={(p) => void loadDoc(p)}
            />
            {detail ? (
              <DocView
                detail={detail}
                allDocs={allDocs}
                onNavigate={openNote}
                onRefresh={refreshAll}
              />
            ) : loading ? (
              <div className="empty-state">
                <p>Loading vault...</p>
              </div>
            ) : (
              <div className="empty-state">
                <h2>{error ? "Could not open note" : "Your shared agent knowledge base"}</h2>
                <p>
                  {error ||
                    "Notes live as plain Markdown files inside your Kovara vault. Directories grow organically as you or your agents add knowledge."}
                </p>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => setNewOpen(true)}
                >
                  <Plus size={13} /> Create first note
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
