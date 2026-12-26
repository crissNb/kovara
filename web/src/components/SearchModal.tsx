import { useEffect, useState } from "react";
import { api } from "../api";
import type { Scope, SearchHit } from "../types";

interface SearchModalProps {
  open: boolean;
  onClose: () => void;
  onSelect: (path: string) => void;
}

function renderSnippet(snippet: string) {
  const cleaned = snippet
    .replace(/```[a-z]*\s*/gi, "")
    .replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_m, target: string, label?: string) => label || target);
  const parts = cleaned.split(/(\[[^\[\]]+\])/g);
  return parts.map((part, i) => {
    if (part.startsWith("[") && part.endsWith("]") && part.length > 2) {
      return (
        <mark
          key={i}
          style={{
            background: "var(--accent-tint)",
            color: "var(--ink)",
            borderBottom: "1px solid var(--accent)",
            padding: "0 1px",
          }}
        >
          {part.slice(1, -1)}
        </mark>
      );
    }
    return <span key={i}>{part}</span>;
  });
}

export function SearchModal({ open, onClose, onSelect }: SearchModalProps) {
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState<Scope | "">("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [activeIndex, setActiveIndex] = useState(0);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setScope("");
    setActiveIndex(0);
    let cancelled = false;
    setLoading(true);
    api
      .search("")
      .then((res) => {
        if (!cancelled) setHits(res);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const timer = setTimeout(() => {
      setLoading(true);
      api
        .search(query, scope || undefined)
        .then((res) => {
          setHits(res);
          setActiveIndex(0);
        })
        .finally(() => setLoading(false));
    }, 100);
    return () => clearTimeout(timer);
  }, [query, scope, open]);

  if (!open) return null;

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      onClose();
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((i) => Math.min(hits.length - 1, i + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((i) => Math.max(0, i - 1));
    } else if (e.key === "Enter" && hits[activeIndex]) {
      e.preventDefault();
      onSelect(hits[activeIndex].path);
      onClose();
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-box"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={handleKeyDown}
      >
        <div className="search-input-wrap">
          <span className="mono" style={{ color: "var(--accent)", fontWeight: 600 }}>
            /
          </span>
          <input
            type="text"
            autoFocus
            placeholder="Query title, path, tag, or body..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <div style={{ display: "inline-flex", gap: 2 }}>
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
          <button
            type="button"
            className="btn btn-ghost"
            style={{ padding: "2px 6px" }}
            onClick={onClose}
          >
            ×
          </button>
        </div>

        <div className="search-results">
          {loading && hits.length === 0 ? (
            <div style={{ padding: 16 }} className="muted mono">
              QUERYING INDEX...
            </div>
          ) : hits.length === 0 ? (
            <div style={{ padding: 16 }} className="muted mono">
              00 MATCHES.
            </div>
          ) : (
            hits.map((hit, idx) => (
              <button
                key={hit.path}
                type="button"
                className={`search-hit ${idx === activeIndex ? "active" : ""}`}
                onMouseEnter={() => setActiveIndex(idx)}
                onClick={() => {
                  onSelect(hit.path);
                  onClose();
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span
                    className="mono"
                    style={{
                      fontSize: 10,
                      color:
                        hit.scope === "project"
                          ? "var(--scope-project)"
                          : "var(--accent)",
                    }}
                  >
                    {hit.scope === "project" ? "◆" : "●"}
                  </span>
                  <span style={{ fontWeight: 600, color: "var(--ink)" }}>{hit.title}</span>
                  {hit.superseded_by && (
                    <span className="mono" style={{ fontSize: 10, color: "var(--signal-warn)" }}>
                      [SUPERSEDED]
                    </span>
                  )}
                  <span
                    className="mono"
                    style={{
                      marginLeft: "auto",
                      fontSize: 10.5,
                      color: "var(--ink-muted)",
                    }}
                  >
                    +{hit.votes.up}/-{hit.votes.down} · {hit.relation_count}E
                  </span>
                </div>
                <div className="ledger-sub">
                  {hit.path}
                  {hit.section_breadcrumb ? ` · § ${hit.section_breadcrumb}` : ""}
                </div>
                {hit.snippet && (
                  <div style={{ fontSize: 12, color: "var(--ink-secondary)" }}>
                    {renderSnippet(hit.snippet)}
                  </div>
                )}
              </button>
            ))
          )}
        </div>

        <div className="search-footer">
          <span>↑↓ SELECT · ↵ OPEN · ESC CLOSE</span>
          <span>{String(hits.length).padStart(2, "0")} RESULTS</span>
        </div>
      </div>
    </div>
  );
}
