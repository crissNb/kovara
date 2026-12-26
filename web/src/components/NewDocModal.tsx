import { useState } from "react";
import { X } from "lucide-react";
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
        title: title.trim() || path.trim().split("/").pop()?.replace(/\.md$/, "") || "Untitled",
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
          <h2>New knowledge note</h2>
          <button type="button" className="btn btn-ghost btn-icon" onClick={onClose}>
            <X size={14} />
          </button>
        </div>

        <form className="form-grid" onSubmit={(e) => void handleSubmit(e)}>
          <div className="field-row">
            <div className="field">
              <label htmlFor="new-path">Path (directories created automatically)</label>
              <input
                id="new-path"
                type="text"
                required
                autoFocus
                list="kovara-dir-suggestions"
                placeholder="e.g. python/sqlite-fts5.md or preferences/commits.md"
                value={path}
                onChange={(e) => setPath(e.target.value)}
                style={{ fontFamily: "var(--font-mono)" }}
              />
              <datalist id="kovara-dir-suggestions">
                {existingDirs.map((d) => (
                  <option key={d} value={`${d}/`} />
                ))}
              </datalist>
            </div>
            <div className="field">
              <label htmlFor="new-scope">Scope</label>
              <select
                id="new-scope"
                value={scope}
                onChange={(e) => setScope(e.target.value as Scope)}
              >
                <option value="global">global</option>
                <option value="project">project</option>
              </select>
            </div>
          </div>

          <div className="field">
            <label htmlFor="new-title">Title</label>
            <input
              id="new-title"
              type="text"
              required
              placeholder="Concise, descriptive title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="new-summary">Summary</label>
            <input
              id="new-summary"
              type="text"
              placeholder="One-sentence takeaway shown in search results"
              value={summary}
              onChange={(e) => setSummary(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="new-tags">Tags (comma-separated)</label>
            <input
              id="new-tags"
              type="text"
              placeholder="python, sqlite, preferences"
              value={tagsRaw}
              onChange={(e) => setTagsRaw(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="new-body">Markdown body</label>
            <textarea
              id="new-body"
              rows={7}
              placeholder="Write durable knowledge, trade-offs, and [[path/to/related]] links..."
              value={body}
              onChange={(e) => setBody(e.target.value)}
              style={{ fontFamily: "var(--font-mono)", fontSize: 12.5 }}
            />
          </div>

          {error && (
            <div style={{ color: "var(--danger)", fontSize: 12.5 }}>{error}</div>
          )}

          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
            <button type="button" className="btn" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Saving..." : "Create note"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
