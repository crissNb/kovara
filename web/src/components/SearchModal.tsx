import { useEffect, useState } from "react";
import { api } from "../api";
import { highlight } from "../lib/text";
import type { SearchFilters, SearchHit } from "../types";
import { KINDS } from "./PropertiesForm";

interface SearchModalProps {
  directories: string[];
  tags: string[];
  onClose: () => void;
  onSelect: (path: string) => void;
}

interface FilterSelectProps {
  label: string;
  value: string | undefined;
  options: readonly string[];
  onChange: (value: string) => void;
}

function FilterSelect({ label, value, options, onChange }: FilterSelectProps) {
  return (
    <select
      className="ribbon-select"
      aria-label={label}
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value)}
    >
      <option value="">{label}</option>
      {options.map((option) => (
        <option key={option}>{option}</option>
      ))}
    </select>
  );
}

function hitFlags(hit: SearchHit): string[] {
  const flags = [];
  if (hit.superseded_by) flags.push("SUPERSEDED");
  else if (hit.inactive) flags.push(hit.inactive.toUpperCase());
  if (hit.needs_review) flags.push("NEEDS REVIEW");
  else if (hit.disputed) flags.push("DISPUTED");
  if (hit.contradicted_by.length > 0) flags.push("CONTRADICTED");
  return flags;
}

const MODES = ["fts", "hybrid"] as const;

export function SearchModal({ directories, tags, onClose, onSelect }: SearchModalProps) {
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<SearchFilters>({});
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [activeIndex, setActiveIndex] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const request = new AbortController();
    const timer = setTimeout(
      () => {
        setLoading(true);
        api
          .search(query, filters, request.signal)
          .then((found) => {
            setHits(found);
            setActiveIndex(0);
            setError(null);
            setLoading(false);
          })
          .catch((err: Error) => {
            if (request.signal.aborted) return;
            setError(err.message);
            setLoading(false);
          });
      },
      query ? 100 : 0
    );
    return () => {
      clearTimeout(timer);
      request.abort();
    };
  }, [query, filters]);

  const setFilter = (name: keyof SearchFilters) => (value: string) =>
    setFilters((current) => ({ ...current, [name]: value }));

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
        role="dialog"
        aria-modal="true"
        aria-label="Search notes"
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
                className={`mode-btn ${(filters.scope ?? "") === s ? "active" : ""}`}
                onClick={() => setFilter("scope")(s)}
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

        <div className="search-filters">
          <FilterSelect
            label="ANY FOLDER"
            value={filters.directory}
            options={directories}
            onChange={setFilter("directory")}
          />
          <FilterSelect
            label="ANY TAG"
            value={filters.tag}
            options={tags}
            onChange={setFilter("tag")}
          />
          <FilterSelect
            label="ANY KIND"
            value={filters.kind}
            options={KINDS}
            onChange={setFilter("kind")}
          />
          <FilterSelect
            label="AUTO MODE"
            value={filters.mode}
            options={MODES}
            onChange={setFilter("mode")}
          />
        </div>

        <div className="search-results">
          {error && <div className="rail-empty error">{error}</div>}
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
                  {hitFlags(hit).map((flag) => (
                    <span key={flag} className="stamp stamp-danger">
                      {flag}
                    </span>
                  ))}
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
                    {highlight(hit.snippet, query).map((part, i) =>
                      part.hit ? <mark key={i}>{part.text}</mark> : part.text
                    )}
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
