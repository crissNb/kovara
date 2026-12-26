import { useEffect, useMemo, useState } from "react";
import DOMPurify from "dompurify";
import { marked } from "marked";
import {
  ArrowDown,
  ArrowUp,
  Check,
  Edit3,
  Eye,
  FolderInput,
  GitBranch,
  Link2,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../api";
import type {
  DocDetailPayload,
  DocListItem,
  RelationType,
} from "../types";

interface DocViewProps {
  detail: DocDetailPayload;
  allDocs: DocListItem[];
  onNavigate: (path: string) => void;
  onRefresh: (selectPath?: string | null) => Promise<void>;
}

const REL_TYPES: RelationType[] = [
  "related",
  "depends_on",
  "supersedes",
  "contradicts",
  "part_of",
];

function renderMarkdownWithWikilinks(markdown: string): string {
  // Replace [[target|label]] outside fenced code blocks with safe data-wikilink anchors
  const parts = markdown.split(/(```[\s\S]*?```|`[^`\n]+`)/g);
  const transformed = parts
    .map((segment, i) => {
      if (i % 2 === 1) return segment;
      return segment.replace(
        /\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|([^\]]+))?\]\]/g,
        (_m, rawTarget: string, label?: string) => {
          const clean = rawTarget.trim();
          const norm = clean.endsWith(".md") ? clean : `${clean}.md`;
          const display = (label || clean).trim();
          return `<a href="#note:${encodeURIComponent(norm)}" class="wikilink" data-wikilink="${encodeURIComponent(norm)}">${display}</a>`;
        }
      );
    })
    .join("");

  const html = marked.parse(transformed, { async: false, gfm: true, breaks: false }) as string;
  return DOMPurify.sanitize(html, {
    ADD_ATTR: ["data-wikilink"],
  });
}

export function DocView({ detail, allDocs, onNavigate, onRefresh }: DocViewProps) {
  const { doc, adjacent, relations, votes_history } = detail;

  const [editing, setEditing] = useState(false);
  const [draftRaw, setDraftRaw] = useState(doc.raw);
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [pendingVote, setPendingVote] = useState<"up" | "down" | null>(null);
  const [voteReason, setVoteReason] = useState("");

  const [showLinkForm, setShowLinkForm] = useState(false);
  const [linkTarget, setLinkTarget] = useState("");
  const [linkType, setLinkType] = useState<RelationType>("related");
  const [linkNote, setLinkNote] = useState("");

  const [showMoveInput, setShowMoveInput] = useState(false);
  const [moveTarget, setMoveTarget] = useState(doc.path);

  useEffect(() => {
    setDraftRaw(doc.raw);
    setEditing(false);
    setPendingVote(null);
    setVoteReason("");
    setShowMoveInput(false);
    setMoveTarget(doc.path);
    setStatusMsg(null);
  }, [doc.path, doc.raw]);

  const dirty = editing && draftRaw !== doc.raw;

  const handleSave = async () => {
    setSaving(true);
    setStatusMsg(null);
    try {
      await api.saveRawDoc(doc.path, draftRaw);
      await onRefresh(doc.path);
      setEditing(false);
      setStatusMsg("Saved");
      setTimeout(() => setStatusMsg(null), 1800);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    if (!editing) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (draftRaw !== doc.raw && !saving) {
          void handleSave();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  const submitVote = async (dir: "up" | "down", reason?: string) => {
    try {
      await api.vote(doc.path, dir, reason);
      setPendingVote(null);
      setVoteReason("");
      await onRefresh(doc.path);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Vote failed");
    }
  };

  const handleAddLink = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!linkTarget.trim()) return;
    try {
      await api.addLink(doc.path, linkTarget.trim(), linkType, linkNote.trim());
      setLinkTarget("");
      setLinkNote("");
      setShowLinkForm(false);
      await onRefresh(doc.path);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Link failed");
    }
  };

  const handleUnlink = async (target: string, type: string) => {
    try {
      await api.removeLink(doc.path, target, type);
      await onRefresh(doc.path);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Unlink failed");
    }
  };

  const handleMove = async (e: React.FormEvent) => {
    e.preventDefault();
    const dst = moveTarget.trim();
    if (!dst || dst === doc.path) {
      setShowMoveInput(false);
      return;
    }
    try {
      const res = await api.moveDoc(doc.path, dst);
      setShowMoveInput(false);
      await onRefresh(res.doc.path);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Move failed");
    }
  };

  const handleDelete = async () => {
    if (!window.confirm(`Delete ${doc.path}? This cannot be undone.`)) return;
    try {
      await api.deleteDoc(doc.path);
      await onRefresh(null);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Delete failed");
    }
  };

  const renderedHtml = useMemo(() => renderMarkdownWithWikilinks(doc.body), [doc.body]);

  const handleMarkdownClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const target = (e.target as HTMLElement).closest("a[data-wikilink]") as
      | HTMLAnchorElement
      | null;
    if (target) {
      e.preventDefault();
      const raw = target.getAttribute("data-wikilink");
      if (raw) {
        onNavigate(decodeURIComponent(raw));
      }
    }
  };

  const pathParts = doc.path.split("/");
  const filename = pathParts.pop() ?? doc.path;
  const linkCandidates = allDocs.filter((d) => d.path !== doc.path);

  return (
    <>
      <section className="doc-pane">
        <div className="doc-toolbar">
          <div className="breadcrumb" title={doc.path}>
            {pathParts.length > 0 ? `${pathParts.join(" / ")} / ` : ""}
            <strong>{filename}</strong>
          </div>

          <div className="doc-toolbar-actions">
            {statusMsg && <span className="muted">{statusMsg}</span>}
            {editing ? (
              <>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!dirty || saving}
                  onClick={() => void handleSave()}
                >
                  <Check size={13} />
                  {saving ? "Saving..." : "Save"}
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setDraftRaw(doc.raw);
                    setEditing(false);
                  }}
                >
                  <Eye size={13} />
                  Preview
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  className="btn"
                  onClick={() => setEditing(true)}
                >
                  <Edit3 size={13} />
                  Edit
                </button>
                <button
                  type="button"
                  className="btn btn-icon"
                  title="Move / rename note (rewrites backlinks)"
                  onClick={() => setShowMoveInput((v) => !v)}
                >
                  <FolderInput size={13} />
                </button>
                <button
                  type="button"
                  className="btn btn-icon btn-danger"
                  title="Delete note"
                  onClick={() => void handleDelete()}
                >
                  <Trash2 size={13} />
                </button>
              </>
            )}
          </div>
        </div>

        {showMoveInput && (
          <form
            onSubmit={(e) => void handleMove(e)}
            style={{
              display: "flex",
              gap: 8,
              padding: "8px 20px",
              borderBottom: "1px solid var(--border)",
              background: "var(--bg)",
              alignItems: "center",
            }}
          >
            <span className="muted" style={{ fontFamily: "var(--font-mono)" }}>
              Move to:
            </span>
            <input
              type="text"
              value={moveTarget}
              onChange={(e) => setMoveTarget(e.target.value)}
              style={{
                flex: 1,
                padding: "4px 8px",
                fontFamily: "var(--font-mono)",
                fontSize: 12,
                border: "1px solid var(--border)",
                borderRadius: 4,
                background: "var(--surface-elevated)",
              }}
            />
            <button type="submit" className="btn btn-primary">
              Move
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => setShowMoveInput(false)}
            >
              Cancel
            </button>
          </form>
        )}

        {editing ? (
          <div className="editor-wrap">
            <textarea
              className="editor-textarea"
              value={draftRaw}
              onChange={(e) => setDraftRaw(e.target.value)}
              spellCheck={false}
            />
          </div>
        ) : (
          <div className="doc-scroll">
            <article className="doc-article">
              <h1 className="doc-title">{doc.title}</h1>
              {doc.summary && <p className="doc-summary">{doc.summary}</p>}

              <div className="meta-bar">
                <span
                  className={`badge ${doc.scope === "project" ? "badge-project" : "badge-global"}`}
                >
                  {doc.scope}
                </span>

                {doc.origin?.repo && (
                  <span className="badge" title={`Origin repo: ${doc.origin.repo}`}>
                    <GitBranch size={11} />
                    {doc.origin.repo}
                  </span>
                )}

                {doc.votes.down >= 2 && doc.votes.down > doc.votes.up && (
                  <span className="badge badge-warn">needs review</span>
                )}

                {doc.tags.map((tag) => (
                  <span key={tag} className="badge">
                    #{tag}
                  </span>
                ))}

                <div className="vote-cluster">
                  <button
                    type="button"
                    className="vote-btn up"
                    title="Upvote (accurate / helpful)"
                    onClick={() =>
                      setPendingVote(pendingVote === "up" ? null : "up")
                    }
                  >
                    <ArrowUp size={12} />
                    {doc.votes.up}
                  </button>
                  <button
                    type="button"
                    className="vote-btn down"
                    title="Downvote (outdated / inaccurate)"
                    onClick={() =>
                      setPendingVote(pendingVote === "down" ? null : "down")
                    }
                  >
                    <ArrowDown size={12} />
                    {doc.votes.down}
                  </button>
                </div>
              </div>

              {pendingVote && (
                <form
                  className="vote-reason-row"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void submitVote(pendingVote, voteReason);
                  }}
                >
                  <input
                    type="text"
                    autoFocus
                    placeholder={
                      pendingVote === "down"
                        ? "Why is this note wrong or stale? (helps maintaining-kovara)"
                        : "Optional note on why this helped..."
                    }
                    value={voteReason}
                    onChange={(e) => setVoteReason(e.target.value)}
                  />
                  <button type="submit" className="btn btn-primary">
                    {pendingVote === "up" ? "Upvote" : "Downvote"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => setPendingVote(null)}
                  >
                    <X size={13} />
                  </button>
                </form>
              )}

              <div
                className="markdown-body"
                onClick={handleMarkdownClick}
                dangerouslySetInnerHTML={{ __html: renderedHtml }}
              />
            </article>
          </div>
        )}
      </section>

      <aside className="inspector">
        {/* Relations */}
        <div>
          <div className="inspector-section-head">
            <h3 className="inspector-heading">
              Relations ({relations.outgoing.length + relations.incoming.length})
            </h3>
            <button
              type="button"
              className="btn btn-ghost btn-icon"
              title="Add relation link"
              onClick={() => setShowLinkForm((v) => !v)}
            >
              <Plus size={13} />
            </button>
          </div>

          {showLinkForm && (
            <form className="link-form" onSubmit={(e) => void handleAddLink(e)}>
              <select
                value={linkTarget}
                onChange={(e) => setLinkTarget(e.target.value)}
                required
              >
                <option value="">Select target note...</option>
                {linkCandidates.map((cand) => (
                  <option key={cand.path} value={cand.path}>
                    {cand.path}
                  </option>
                ))}
              </select>
              <select
                value={linkType}
                onChange={(e) => setLinkType(e.target.value as RelationType)}
              >
                {REL_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
              <input
                type="text"
                placeholder="Optional note..."
                value={linkNote}
                onChange={(e) => setLinkNote(e.target.value)}
              />
              <div style={{ display: "flex", gap: 6 }}>
                <button type="submit" className="btn btn-primary" style={{ flex: 1 }}>
                  <Link2 size={12} /> Link
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => setShowLinkForm(false)}
                >
                  Cancel
                </button>
              </div>
            </form>
          )}

          <div className="inspector-list">
            {relations.outgoing.map((edge) => (
              <div
                key={`out:${edge.target}:${edge.type}`}
                className="inspector-link-row"
              >
                <button
                  type="button"
                  className="inspector-link-btn"
                  disabled={!edge.exists}
                  onClick={() => edge.exists && onNavigate(edge.target)}
                >
                  <span className="inspector-link-title">
                    {edge.target_title || edge.target}
                  </span>
                  <span className="inspector-link-sub">
                    → {edge.target}
                    {!edge.exists ? " [missing]" : ""}
                  </span>
                  {edge.note && (
                    <span className="inspector-link-sub">{edge.note}</span>
                  )}
                </button>
                <span className={`rel-tag ${edge.type}`}>{edge.type}</span>
                {edge.origin_kind === "frontmatter" && (
                  <button
                    type="button"
                    className="btn btn-ghost btn-icon"
                    style={{ padding: 2 }}
                    title="Remove relation"
                    onClick={() => void handleUnlink(edge.target, edge.type)}
                  >
                    <X size={11} />
                  </button>
                )}
              </div>
            ))}

            {relations.incoming.map((edge) => (
              <div
                key={`in:${edge.source}:${edge.type}`}
                className="inspector-link-row"
              >
                <button
                  type="button"
                  className="inspector-link-btn"
                  onClick={() => onNavigate(edge.source)}
                >
                  <span className="inspector-link-title">
                    {edge.source_title || edge.source}
                  </span>
                  <span className="inspector-link-sub">← {edge.source}</span>
                </button>
                <span className={`rel-tag ${edge.type}`}>{edge.type}</span>
              </div>
            ))}

            {relations.outgoing.length === 0 && relations.incoming.length === 0 && (
              <div className="muted">No links yet.</div>
            )}
          </div>
        </div>

        {/* Adjacent Notes */}
        <div>
          <div className="inspector-section-head">
            <h3 className="inspector-heading">Adjacent</h3>
          </div>
          <div className="inspector-list">
            {adjacent.same_dir.map((item) => (
              <div key={item.path} className="inspector-link-row">
                <button
                  type="button"
                  className="inspector-link-btn"
                  onClick={() => onNavigate(item.path)}
                >
                  <span className="inspector-link-title">{item.title}</span>
                  <span className="inspector-link-sub">{item.path}</span>
                </button>
                <span className="rel-tag">sibling</span>
              </div>
            ))}
            {adjacent.parent_dir.map((item) => (
              <div key={item.path} className="inspector-link-row">
                <button
                  type="button"
                  className="inspector-link-btn"
                  onClick={() => onNavigate(item.path)}
                >
                  <span className="inspector-link-title">{item.title}</span>
                  <span className="inspector-link-sub">{item.path}</span>
                </button>
                <span className="rel-tag">parent</span>
              </div>
            ))}
            {adjacent.child_dirs.map((item) => (
              <div key={item.path} className="inspector-link-row">
                <button
                  type="button"
                  className="inspector-link-btn"
                  onClick={() => onNavigate(item.path)}
                >
                  <span className="inspector-link-title">{item.title}</span>
                  <span className="inspector-link-sub">{item.path}</span>
                </button>
                <span className="rel-tag">child</span>
              </div>
            ))}
            {adjacent.same_dir.length === 0 &&
              adjacent.parent_dir.length === 0 &&
              adjacent.child_dirs.length === 0 && (
                <div className="muted">No neighboring notes in hierarchy.</div>
              )}
          </div>
        </div>

        {/* Vote History */}
        <div>
          <div className="inspector-section-head">
            <h3 className="inspector-heading">Vote Log</h3>
          </div>
          <div className="inspector-list">
            {votes_history.length === 0 ? (
              <div className="muted">No votes logged yet.</div>
            ) : (
              votes_history.slice(0, 8).map((ev, idx) => (
                <div key={`${ev.timestamp}-${idx}`} className="inspector-link-row">
                  <span
                    style={{
                      fontFamily: "var(--font-mono)",
                      fontSize: 11,
                      fontWeight: 500,
                      color:
                        ev.direction === "up"
                          ? "var(--vote-up)"
                          : "var(--vote-down)",
                    }}
                  >
                    {ev.direction === "up" ? "+1" : "-1"}
                  </span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="inspector-link-sub" style={{ color: "var(--ink-secondary)" }}>
                      {ev.reason || "(no reason)"}
                    </div>
                    <div className="inspector-link-sub">
                      {ev.by} · {ev.timestamp.slice(0, 10)}
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </aside>
    </>
  );
}
