import { useEffect, useState } from "react";
import { Search, X } from "lucide-react";
import { api } from "../api";
import type { SearchHit } from "../types";

interface SearchModalProps {
  open: boolean;
  onClose: () => void;
  onSelect: (path: string) => void;
}

function renderSnippet(snippet: string) {
  // Clean raw markdown fences/wikilinks and highlight FTS5 [match] tokens gently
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
            background: "var(--accent-soft)",
            color: "var(--ink)",
            padding: "0 2px",
            borderRadius: 2,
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
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [activeIndex, setActiveIndex] = useState(0);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) return;
    setQuery("");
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
        .search(query)
        .then((res) => {
          setHits(res);
          setActiveIndex(0);
        })
        .finally(() => setLoading(false));
    }, 110);
    return () => clearTimeout(timer);
  }, [query, open]);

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
          <Search size={16} style={{ color: "var(--ink-muted)" }} />
          <input
            type="text"
            autoFocus
            placeholder="Search knowledge by title, path, tag, or content..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button type="button" className="btn btn-ghost btn-icon" onClick={onClose}>
            <X size={14} />
          </button>
        </div>

        <div className="search-results">
          {loading && hits.length === 0 ? (
            <div style={{ padding: 16 }} className="muted">
              Searching...
            </div>
          ) : hits.length === 0 ? (
            <div style={{ padding: 16 }} className="muted">
              No matching notes.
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
                  <span style={{ fontWeight: 500, color: "var(--ink)" }}>{hit.title}</span>
                  <span
                    className={`badge ${
                      hit.scope === "project" ? "badge-project" : "badge-global"
                    }`}
                  >
                    {hit.scope}
                  </span>
                  <span
                    style={{
                      marginLeft: "auto",
                      fontFamily: "var(--font-mono)",
                      fontSize: 11,
                      color: "var(--ink-muted)",
                    }}
                  >
                    +{hit.votes.up}/-{hit.votes.down}
                  </span>
                </div>
                <div className="inspector-link-sub">{hit.path}</div>
                {hit.snippet && (
                  <div style={{ fontSize: 12, color: "var(--ink-secondary)" }}>
                    {renderSnippet(hit.snippet)}
                  </div>
                )}
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
