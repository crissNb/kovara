import { useMemo, useState } from "react";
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

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

export function SidebarTree({
  tree,
  loading = false,
  selectedPath,
  onSelect,
}: SidebarTreeProps) {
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
    const padLeft = 14 + depth * 14;

    if (node.kind === "directory") {
      const isCollapsed = Boolean(collapsed[node.path]) && !filterText.trim();
      return (
        <div key={`dir:${node.path}`}>
          <button
            type="button"
            className="tree-row"
            style={{ paddingLeft: `${padLeft}px` }}
            onClick={() => toggleDir(node.path)}
          >
            <span className="tree-caret">{isCollapsed ? "▸" : "▾"}</span>
            <span className="tree-dir-name">{node.name}/</span>
            <span className="tree-count">{pad2(node.doc_count)}</span>
          </button>
          {!isCollapsed && node.children.length > 0 && (
            <div className="tree-branch-children">
              <span
                className="tree-guide-line"
                style={{ left: `${padLeft + 5}px` }}
              />
              {node.children.map((child) => renderNode(child, depth + 1))}
            </div>
          )}
        </div>
      );
    }

    const selected = selectedPath === node.path;

    return (
      <button
        key={node.path}
        type="button"
        className={`tree-row ${selected ? "selected" : ""}`}
        style={{ paddingLeft: `${padLeft + 12}px` }}
        onClick={() => onSelect(node.path)}
        title={node.path}
      >
        <span className="tree-doc-label">{node.title || node.name}</span>
        {node.scope === "project" && (
          <span className="tree-glyph-project" title="Project-scoped note">
            ◆
          </span>
        )}
        {node.needs_review && (
          <span className="tree-glyph-warn" title="Downvoted / needs review">
            !
          </span>
        )}
      </button>
    );
  };

  return (
    <aside className="index-rail">
      <div className="index-controls">
        <input
          type="search"
          className="index-filter"
          placeholder="Filter path or title..."
          value={filterText}
          onChange={(e) => setFilterText(e.target.value)}
        />
        <div className="scope-strip" role="tablist" aria-label="Scope filter">
          {(["all", "global", "project"] as const).map((s) => (
            <button
              key={s}
              type="button"
              className={`scope-tab ${scopeFilter === s ? "active" : ""}`}
              onClick={() => setScopeFilter(s)}
            >
              {s.toUpperCase()}
            </button>
          ))}
        </div>
      </div>

      <div className="tree-scroll">
        {loading && !tree ? (
          <div style={{ padding: "18px 14px" }} className="muted mono">
            LOADING INDEX...
          </div>
        ) : !visibleTree || visibleTree.children.length === 0 ? (
          <div style={{ padding: "18px 14px" }} className="muted mono">
            {tree && tree.doc_count > 0
              ? "NO NOTES MATCH FILTER."
              : "00 NOTES IN VAULT."}
          </div>
        ) : (
          visibleTree.children.map((child) => renderNode(child, 0))
        )}
      </div>
    </aside>
  );
}
