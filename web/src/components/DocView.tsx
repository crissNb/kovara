import { useEffect, useMemo, useState } from "react";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { api } from "../api";
import type {
  DocDetailPayload,
  DocListItem,
  RelationType,
} from "../types";

interface DocViewProps {
  detail: DocDetailPayload;
  allDocs: DocListItem[];
  trail: string[];
  showLeft: boolean;
  showRight: boolean;
  onToggleLeft: () => void;
  onToggleRight: () => void;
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
  const parts = markdown.split(/(```[\s\S]*?```|`[^`\n]+`)/g);
  const transformed = parts
    .map((segment, i) => {
      if (i % 2 === 1) return segment;
      return segment.replace(
        /(?<!!)\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|([^\]]+))?\]\]/g,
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
  return DOMPurify.sanitize(html, { ADD_ATTR: ["data-wikilink"] });
}

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

export function DocView({
  detail,
  allDocs,
  trail,
  showLeft,
  showRight,
  onToggleLeft,
  onToggleRight,
  onNavigate,
  onRefresh,
}: DocViewProps) {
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

  const [hoverPreview, setHoverPreview] = useState<{
    item: DocListItem;
    x: number;
    y: number;
  } | null>(null);

  useEffect(() => {
    setDraftRaw(doc.raw);
    setEditing(false);
    setPendingVote(null);
    setVoteReason("");
    setShowMoveInput(false);
    setMoveTarget(doc.path);
    setStatusMsg(null);
    setHoverPreview(null);
  }, [doc.path, doc.raw]);

  const dirty = editing && draftRaw !== doc.raw;

  const handleSave = async () => {
    setSaving(true);
    setStatusMsg(null);
    try {
      await api.saveRawDoc(doc.path, draftRaw);
      await onRefresh(doc.path);
      setEditing(false);
      setStatusMsg("SAVED");
      setTimeout(() => setStatusMsg(null), 1800);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "SAVE FAILED");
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
      setStatusMsg(err instanceof Error ? err.message : "VOTE FAILED");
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
      setStatusMsg(err instanceof Error ? err.message : "LINK FAILED");
    }
  };

  const handleUnlink = async (target: string, type: string) => {
    try {
      await api.removeLink(doc.path, target, type);
      await onRefresh(doc.path);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "UNLINK FAILED");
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
      setStatusMsg(err instanceof Error ? err.message : "MOVE FAILED");
    }
  };

  const handleDelete = async () => {
    if (!window.confirm(`Delete ${doc.path}? This cannot be undone.`)) return;
    try {
      await api.deleteDoc(doc.path);
      await onRefresh(null);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "DELETE FAILED");
    }
  };

  const renderedHtml = useMemo(() => renderMarkdownWithWikilinks(doc.body), [doc.body]);

  const docsByLookup = useMemo(() => {
    const map = new Map<string, DocListItem>();
    for (const item of allDocs) {
      map.set(item.path, item);
      const stem = item.path.split("/").pop() ?? item.path;
      if (!map.has(stem)) map.set(stem, item);
    }
    return map;
  }, [allDocs]);

  const handleMarkdownClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const target = (e.target as HTMLElement).closest("a[data-wikilink]") as
      | HTMLAnchorElement
      | null;
    if (target) {
      e.preventDefault();
      const raw = target.getAttribute("data-wikilink");
      if (raw) {
        setHoverPreview(null);
        onNavigate(decodeURIComponent(raw));
      }
    }
  };

  const handleMarkdownMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    const anchor = (e.target as HTMLElement).closest("a[data-wikilink]") as
      | HTMLAnchorElement
      | null;
    if (!anchor) {
      if (hoverPreview) setHoverPreview(null);
      return;
    }
    const raw = anchor.getAttribute("data-wikilink");
    if (!raw) return;
    const key = decodeURIComponent(raw);
    const matched = docsByLookup.get(key) ?? docsByLookup.get(key.split("/").pop() ?? key);
    if (!matched) {
      setHoverPreview(null);
      return;
    }
    const rect = anchor.getBoundingClientRect();
    const x = Math.min(window.innerWidth - 304, Math.max(12, rect.left));
    const y = rect.bottom + 8 + 140 > window.innerHeight ? rect.top - 132 : rect.bottom + 8;
    setHoverPreview({ item: matched, x, y });
  };

  const pathParts = doc.path.split("/");
  const filename = pathParts.pop() ?? doc.path;
  const linkCandidates = allDocs.filter((d) => d.path !== doc.path);
  const priorTrail = trail.filter((p) => p !== doc.path).slice(-3);
  const totalRels = relations.outgoing.length + relations.incoming.length;
  const totalAdj =
    adjacent.same_dir.length + adjacent.parent_dir.length + adjacent.child_dirs.length;
  const needsReview = doc.votes.down >= 2 && doc.votes.down > doc.votes.up;

  return (
    <>
      <section className="doc-pane">
        <div className="doc-toolbar">
          <div className="doc-toolbar-left">
            <button
              type="button"
              className="rail-toggle"
              title="Toggle index rail ([)"
              onClick={onToggleLeft}
            >
              {showLeft ? "«" : "»"}
            </button>
            <div className="breadcrumb" title={doc.path}>
              {pathParts.length > 0 ? `${pathParts.join(" / ")} / ` : ""}
              <strong>{filename}</strong>
            </div>
          </div>

          <div className="doc-toolbar-actions">
            {statusMsg && <span className="muted mono">{statusMsg}</span>}
            {editing ? (
              <>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!dirty || saving}
                  onClick={() => void handleSave()}
                >
                  {saving ? "SAVING..." : "SAVE ⌘S"}
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setDraftRaw(doc.raw);
                    setEditing(false);
                  }}
                >
                  PREVIEW
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  className="btn"
                  onClick={() => setEditing(true)}
                >
                  EDIT
                </button>
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => setShowMoveInput((v) => !v)}
                >
                  MOVE
                </button>
                <button
                  type="button"
                  className="btn btn-danger"
                  onClick={() => void handleDelete()}
                >
                  DELETE
                </button>
                <button
                  type="button"
                  className="rail-toggle"
                  title="Toggle context rail (])"
                  onClick={onToggleRight}
                >
                  {showRight ? "»" : "«"}
                </button>
              </>
            )}
          </div>
        </div>

        {priorTrail.length > 0 && !editing && (
          <div className="trail-bar">
            <span>TRAIL</span>
            {priorTrail.map((p) => (
              <span key={p} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <button
                  type="button"
                  className="trail-btn"
                  onClick={() => onNavigate(p)}
                >
                  {p}
                </button>
                <span>→</span>
              </span>
            ))}
            <span style={{ color: "var(--ink)" }}>{doc.path}</span>
          </div>
        )}

        {showMoveInput && (
          <form
            onSubmit={(e) => void handleMove(e)}
            style={{
              display: "flex",
              gap: 8,
              padding: "8px 16px",
              borderBottom: "1px solid var(--rule)",
              background: "var(--bg)",
              alignItems: "center",
            }}
          >
            <span className="muted mono">MOVE TO</span>
            <input
              type="text"
              value={moveTarget}
              onChange={(e) => setMoveTarget(e.target.value)}
              style={{
                flex: 1,
                padding: "4px 8px",
                fontFamily: "var(--font-mono)",
                fontSize: 11.5,
                border: "1px solid var(--rule-strong)",
                background: "var(--sheet)",
                outline: "none",
              }}
            />
            <button type="submit" className="btn btn-primary">
              APPLY
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => setShowMoveInput(false)}
            >
              CANCEL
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

              {/* Specimen Metadata Ledger */}
              <div className="spec-ledger">
                <div className="spec-row">
                  <span className="spec-key">SCOPE</span>
                  <div className="spec-val">
                    <span
                      className={
                        doc.scope === "project"
                          ? "scope-label-project"
                          : "scope-label-global"
                      }
                    >
                      {doc.scope === "project" ? "◆ PROJECT" : "● GLOBAL"}
                    </span>
                    {doc.origin?.repo && (
                      <span style={{ color: "var(--ink-secondary)" }}>
                        / {doc.origin.repo}
                      </span>
                    )}
                    {doc.pinned && <span className="stamp stamp-accent">PINNED</span>}
                    {needsReview && <span className="stamp stamp-danger">NEEDS REVIEW</span>}
                  </div>

                  <div className="vote-cluster">
                    <button
                      type="button"
                      className="vote-btn up"
                      title="Upvote (verified / accurate)"
                      onClick={() => setPendingVote(pendingVote === "up" ? null : "up")}
                    >
                      ▲ {doc.votes.up}
                    </button>
                    <button
                      type="button"
                      className="vote-btn down"
                      title="Downvote (outdated / inaccurate)"
                      onClick={() => setPendingVote(pendingVote === "down" ? null : "down")}
                    >
                      ▼ {doc.votes.down}
                    </button>
                  </div>
                </div>

                {(doc.tags.length > 0 || doc.updated_at || doc.verified_at) && (
                  <div className="spec-row">
                    {doc.tags.length > 0 && (
                      <>
                        <span className="spec-key">TAGS</span>
                        <span className="spec-val spec-tags">
                          {doc.tags.join(" / ")}
                        </span>
                      </>
                    )}
                    {(doc.verified_at || doc.updated_at) && (
                      <span
                        className="mono muted"
                        style={{ marginLeft: "auto", fontSize: 10.5 }}
                      >
                        {doc.verified_at
                          ? `VERIFIED ${doc.verified_at.slice(0, 10)}`
                          : `UPDATED ${doc.updated_at?.slice(0, 10)}`}
                      </span>
                    )}
                  </div>
                )}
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
                        ? "Reason why this note is stale or inaccurate..."
                        : "Optional verification note..."
                    }
                    value={voteReason}
                    onChange={(e) => setVoteReason(e.target.value)}
                  />
                  <button type="submit" className="btn btn-primary">
                    {pendingVote === "up" ? "CONFIRM ▲" : "CONFIRM ▼"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => setPendingVote(null)}
                  >
                    ×
                  </button>
                </form>
              )}

              <div
                className="markdown-body"
                onClick={handleMarkdownClick}
                onMouseMove={handleMarkdownMouseMove}
                onMouseLeave={() => setHoverPreview(null)}
                dangerouslySetInnerHTML={{ __html: renderedHtml }}
              />
            </article>

            {hoverPreview && (
              <div
                className="wikilink-preview"
                style={{ left: hoverPreview.x, top: hoverPreview.y }}
              >
                <div className="wikilink-preview-path">{hoverPreview.item.path}</div>
                <div className="wikilink-preview-title">{hoverPreview.item.title}</div>
                {hoverPreview.item.summary && (
                  <div className="wikilink-preview-summary">
                    {hoverPreview.item.summary}
                  </div>
                )}
                <div className="wikilink-preview-meta">
                  <span>
                    {hoverPreview.item.scope === "project" ? "◆ PROJECT" : "● GLOBAL"}
                  </span>
                  <span>
                    ▲{hoverPreview.item.votes.up} ▼{hoverPreview.item.votes.down}
                  </span>
                </div>
              </div>
            )}
          </div>
        )}
      </section>

      {showRight && (
        <aside className="context-rail">
          {/* 01 Relations */}
          <div>
            <div className="rail-section-head">
              <h3 className="rail-heading">01 RELATIONS · {pad2(totalRels)}</h3>
              <button
                type="button"
                className="rail-action"
                onClick={() => setShowLinkForm((v) => !v)}
              >
                {showLinkForm ? "CLOSE" : "+ LINK"}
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
                  placeholder="Optional relation note..."
                  value={linkNote}
                  onChange={(e) => setLinkNote(e.target.value)}
                />
                <div style={{ display: "flex", gap: 6 }}>
                  <button type="submit" className="btn btn-primary" style={{ flex: 1 }}>
                    ADD EDGE
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => setShowLinkForm(false)}
                  >
                    CANCEL
                  </button>
                </div>
              </form>
            )}

            <div className="ledger-list">
              {relations.outgoing.map((edge) => (
                <div
                  key={`out:${edge.target}:${edge.type}`}
                  className="ledger-row"
                >
                  <span className="ledger-arrow">→</span>
                  <button
                    type="button"
                    className="ledger-btn"
                    disabled={!edge.exists}
                    onClick={() => edge.exists && onNavigate(edge.target)}
                  >
                    <span className="ledger-title">
                      {edge.target_title || edge.target}
                    </span>
                    <span className="ledger-sub">
                      {edge.target}
                      {!edge.exists ? " [MISSING]" : ""}
                    </span>
                    {edge.note && <span className="ledger-sub">{edge.note}</span>}
                  </button>
                  <span className={`rel-type-text ${edge.type}`}>{edge.type}</span>
                  {edge.origin_kind === "frontmatter" && (
                    <button
                      type="button"
                      className="unlink-btn"
                      title="Remove relation"
                      onClick={() => void handleUnlink(edge.target, edge.type)}
                    >
                      ×
                    </button>
                  )}
                </div>
              ))}

              {relations.incoming.map((edge) => (
                <div
                  key={`in:${edge.source}:${edge.type}`}
                  className="ledger-row"
                >
                  <span className="ledger-arrow">←</span>
                  <button
                    type="button"
                    className="ledger-btn"
                    onClick={() => onNavigate(edge.source)}
                  >
                    <span className="ledger-title">
                      {edge.source_title || edge.source}
                    </span>
                    <span className="ledger-sub">{edge.source}</span>
                  </button>
                  <span className={`rel-type-text ${edge.type}`}>{edge.type}</span>
                </div>
              ))}

              {totalRels === 0 && (
                <div className="muted mono" style={{ padding: "10px 4px" }}>
                  NO EDGES RECORDED
                </div>
              )}
            </div>
          </div>

          {/* 02 Adjacent */}
          <div>
            <div className="rail-section-head">
              <h3 className="rail-heading">02 ADJACENT · {pad2(totalAdj)}</h3>
            </div>
            <div className="ledger-list">
              {adjacent.same_dir.map((item) => (
                <div key={item.path} className="ledger-row">
                  <span className="ledger-arrow">·</span>
                  <button
                    type="button"
                    className="ledger-btn"
                    onClick={() => onNavigate(item.path)}
                  >
                    <span className="ledger-title">{item.title}</span>
                    <span className="ledger-sub">{item.path}</span>
                  </button>
                  <span className="rel-type-text">sibling</span>
                </div>
              ))}
              {adjacent.parent_dir.map((item) => (
                <div key={item.path} className="ledger-row">
                  <span className="ledger-arrow">↑</span>
                  <button
                    type="button"
                    className="ledger-btn"
                    onClick={() => onNavigate(item.path)}
                  >
                    <span className="ledger-title">{item.title}</span>
                    <span className="ledger-sub">{item.path}</span>
                  </button>
                  <span className="rel-type-text">parent</span>
                </div>
              ))}
              {adjacent.child_dirs.map((item) => (
                <div key={item.path} className="ledger-row">
                  <span className="ledger-arrow">↓</span>
                  <button
                    type="button"
                    className="ledger-btn"
                    onClick={() => onNavigate(item.path)}
                  >
                    <span className="ledger-title">{item.title}</span>
                    <span className="ledger-sub">{item.path}</span>
                  </button>
                  <span className="rel-type-text">child</span>
                </div>
              ))}
              {totalAdj === 0 && (
                <div className="muted mono" style={{ padding: "10px 4px" }}>
                  NO HIERARCHICAL NEIGHBORS
                </div>
              )}
            </div>
          </div>

          {/* 03 Vote Log */}
          <div>
            <div className="rail-section-head">
              <h3 className="rail-heading">
                03 VOTE LOG · {pad2(votes_history.length)}
              </h3>
            </div>
            <div className="ledger-list">
              {votes_history.length === 0 ? (
                <div className="muted mono" style={{ padding: "10px 4px" }}>
                  NO VOTES LOGGED
                </div>
              ) : (
                votes_history.slice(0, 8).map((ev, idx) => (
                  <div key={`${ev.timestamp}-${idx}`} className="ledger-row">
                    <span
                      className="mono"
                      style={{
                        fontSize: 11,
                        fontWeight: 600,
                        color:
                          ev.direction === "up"
                            ? "var(--signal-ok)"
                            : "var(--signal-danger)",
                      }}
                    >
                      {ev.direction === "up" ? "+1" : "-1"}
                    </span>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div
                        className="ledger-sub"
                        style={{ color: "var(--ink-secondary)", whiteSpace: "normal" }}
                      >
                        {ev.reason || "(no reason)"}
                      </div>
                      <div className="ledger-sub">
                        {ev.by} · {ev.timestamp.slice(0, 10)}
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </aside>
      )}
    </>
  );
}
