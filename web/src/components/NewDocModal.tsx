import { useState } from "react";
import { api } from "../api";
import type { Scope } from "../types";

interface NewDocModalProps {
  open: boolean;
  existingDirs: string[];
  onClose: () => void;
  onCreated: (path: string) => void;
}

export function NewDocModal({
  open,
  existingDirs,
  onClose,
  onCreated,
}: NewDocModalProps) {
  const [path, setPath] = useState("");
  const [title, setTitle] = useState("");
  const [summary, setSummary] = useState("");
  const [scope, setScope] = useState<Scope>("global");
  const [tagsRaw, setTagsRaw] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (!open) return null;

  const applyDirPrefix = (dir: string) => {
    const filePart = path.includes("/") ? path.split("/").pop() ?? "" : path;
    setPath(`${dir}/${filePart}`);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const tags = tagsRaw
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const created = await api.createDoc({
        path: path.trim(),
        title:
          title.trim() ||
          path.trim().split("/").pop()?.replace(/\.md$/, "") ||
          "Untitled",
        summary: summary.trim(),
        scope,
        tags,
        body,
      });
      setPath("");
      setTitle("");
      setSummary("");
      setTagsRaw("");
      setBody("");
      onCreated(created.path);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create note");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-box" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h2>NEW ARCHIVE ENTRY</h2>
          <button
            type="button"
            className="btn btn-ghost"
            style={{ padding: "2px 6px" }}
            onClick={onClose}
          >
            ×
          </button>
        </div>

        <form className="form-grid" onSubmit={(e) => void handleSubmit(e)}>
          <div className="field-row">
            <div className="field">
              <label htmlFor="new-path">VAULT PATH (DIRS CREATED ORGANICALLY)</label>
              {existingDirs.length > 0 && (
                <div className="dir-chip-bar">
                  {existingDirs.slice(0, 8).map((d) => (
                    <button
                      key={d}
                      type="button"
                      className="dir-chip"
                      onClick={() => applyDirPrefix(d)}
                    >
                      {d}/
                    </button>
                  ))}
                </div>
              )}
              <input
                id="new-path"
                type="text"
                required
                autoFocus
                placeholder="e.g. python/sqlite-fts5.md or preferences/commits.md"
                value={path}
                onChange={(e) => setPath(e.target.value)}
                className="mono"
              />
            </div>
            <div className="field">
              <label htmlFor="new-scope">SCOPE</label>
              <select
                id="new-scope"
                className="mono"
                value={scope}
                onChange={(e) => setScope(e.target.value as Scope)}
              >
                <option value="global">global</option>
                <option value="project">project</option>
              </select>
            </div>
          </div>

          <div className="field">
            <label htmlFor="new-title">TITLE</label>
            <input
              id="new-title"
              type="text"
              required
              placeholder="Specific, searchable title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="new-summary">ONE-SENTENCE SUMMARY</label>
            <input
              id="new-summary"
              type="text"
              placeholder="Core rule or takeaway surfaced in search_kb"
              value={summary}
              onChange={(e) => setSummary(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="new-tags">TAGS (COMMA-SEPARATED)</label>
            <input
              id="new-tags"
              type="text"
              placeholder="python, sqlite, preferences"
              value={tagsRaw}
              onChange={(e) => setTagsRaw(e.target.value)}
              className="mono"
            />
          </div>

          <div className="field">
            <label htmlFor="new-body">MARKDOWN BODY</label>
            <textarea
              id="new-body"
              rows={7}
              placeholder="Record durable rules, reasoning, and [[path/to/related]] links..."
              value={body}
              onChange={(e) => setBody(e.target.value)}
              className="mono"
              style={{ fontSize: 12 }}
            />
          </div>

          {error && (
            <div className="mono" style={{ color: "var(--signal-danger)", fontSize: 11.5 }}>
              {error}
            </div>
          )}

          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
            <button type="button" className="btn" onClick={onClose}>
              CANCEL
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "STORING..." : "STORE NOTE"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
