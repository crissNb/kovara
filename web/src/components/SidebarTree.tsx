import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, FileText, Folder } from "lucide-react";
import type { Scope, TreeNode } from "../types";

interface SidebarTreeProps {
  tree: TreeNode | null;
  loading?: boolean;
  selectedPath: string | null;
  onSelect: (path: string) => void;
}

function filterTree(
  node: TreeNode,
  query: string,
  scope: Scope | "all"
): TreeNode | null {
  if (node.kind === "doc") {
    if (scope !== "all" && node.scope !== scope) return null;
    if (query) {
      const q = query.toLowerCase();
      const hay = `${node.path} ${node.title ?? ""}`.toLowerCase();
      if (!hay.includes(q)) return null;
    }
    return node;
  }

  const kept: TreeNode[] = [];
  for (const child of node.children) {
    const res = filterTree(child, query, scope);
    if (res) kept.push(res);
  }
  if (kept.length === 0 && node.path !== "") return null;
  const docCount = kept.reduce(
    (sum, c) => sum + (c.kind === "doc" ? 1 : c.doc_count),
    0
  );
  return { ...node, doc_count: docCount, children: kept };
}

export function SidebarTree({ tree, loading = false, selectedPath, onSelect }: SidebarTreeProps) {
  const [filterText, setFilterText] = useState("");
  const [scopeFilter, setScopeFilter] = useState<Scope | "all">("all");
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});

  const visibleTree = useMemo(() => {
    if (!tree) return null;
    return filterTree(tree, filterText.trim(), scopeFilter);
  }, [tree, filterText, scopeFilter]);

  const toggleDir = (dirPath: string) => {
    setCollapsed((prev) => ({ ...prev, [dirPath]: !prev[dirPath] }));
  };

  const renderNode = (node: TreeNode, depth: number) => {
    if (node.kind === "directory") {
      const isCollapsed = Boolean(collapsed[node.path]) && !filterText.trim();
      return (
        <div key={`dir:${node.path}`}>
          <button
            type="button"
            className="tree-row"
            style={{ paddingLeft: `${8 + depth * 14}px` }}
            onClick={() => toggleDir(node.path)}
          >
            {isCollapsed ? (
              <ChevronRight size={13} strokeWidth={1.75} />
            ) : (
              <ChevronDown size={13} strokeWidth={1.75} />
            )}
            <Folder size={13} strokeWidth={1.6} />
            <span className="tree-dir-name">{node.name}</span>
            <span className="tree-count">{node.doc_count}</span>
          </button>
          {!isCollapsed &&
            node.children.map((child) => renderNode(child, depth + 1))}
        </div>
      );
    }

    const selected = selectedPath === node.path;
    const net = (node.votes?.up ?? 0) - (node.votes?.down ?? 0);

    return (
      <button
        key={node.path}
        type="button"
        className={`tree-row ${selected ? "selected" : ""}`}
        style={{ paddingLeft: `${12 + depth * 14}px` }}
        onClick={() => onSelect(node.path)}
        title={node.path}
      >
        <FileText size={12.5} strokeWidth={1.6} style={{ flexShrink: 0, opacity: 0.65 }} />
        <span className="tree-doc-label">{node.title || node.name}</span>
        {node.scope === "project" && (
          <span className="pip pip-project" title="Project-scoped" />
        )}
        {node.needs_review ? (
          <span className="pip pip-down" title="Downvoted / needs review" />
        ) : net > 0 ? (
          <span className="pip pip-up" title={`+${node.votes?.up}/-${node.votes?.down}`} />
        ) : null}
      </button>
    );
  };

  return (
    <aside className="sidebar">
      <div className="sidebar-controls">
        <input
          type="search"
          className="sidebar-filter-input"
          placeholder="Filter notes..."
          value={filterText}
          onChange={(e) => setFilterText(e.target.value)}
        />
        <div className="scope-pills" role="tablist" aria-label="Scope filter">
          {(["all", "global", "project"] as const).map((s) => (
            <button
              key={s}
              type="button"
              className={`scope-pill ${scopeFilter === s ? "active" : ""}`}
              onClick={() => setScopeFilter(s)}
            >
              {s === "all" ? "All" : s === "global" ? "Global" : "Project"}
            </button>
          ))}
        </div>
      </div>

      <div className="tree-scroll">
        {loading && !tree ? (
          <div style={{ padding: "20px 12px" }} className="muted">
            Loading notes...
          </div>
        ) : !visibleTree || visibleTree.children.length === 0 ? (
          <div style={{ padding: "20px 12px" }} className="muted">
            {tree && tree.doc_count > 0
              ? "No notes match this filter."
              : "Vault is empty. Create a note or ingest via kovara-cli."}
          </div>
        ) : (
          visibleTree.children.map((child) => renderNode(child, 0))
        )}
      </div>
    </aside>
  );
}
