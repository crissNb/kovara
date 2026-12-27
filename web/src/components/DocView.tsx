import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../api";
import { renderMarkdown } from "../lib/markdown";
import { findNote, notePathOf } from "../lib/text";
import type { DocDetailPayload, DocListItem, NoteProperties, RelationType } from "../types";
import { Concerns } from "./Concerns";
import { HistoryPanel } from "./HistoryPanel";
import { NoteCombobox } from "./NoteCombobox";
import { PropertiesForm } from "./PropertiesForm";

interface DocViewProps {
  detail: DocDetailPayload;
  allDocs: DocListItem[];
  trail: string[];
  gitEnabled: boolean;
  gone: boolean; // deleted or moved by someone else while it was edited here
  showLeft: boolean;
  showRight: boolean;
  onDirtyChange: (dirty: boolean) => void;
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

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

export function DocView({
  detail,
  allDocs,
  trail,
  gitEnabled,
  gone,
  showLeft,
  showRight,
  onDirtyChange,
  onToggleLeft,
  onToggleRight,
  onNavigate,
  onRefresh,
}: DocViewProps) {
  const { doc, adjacent, relations, votes_history } = detail;

  // The text that is edited, and the version it started from. App gives every note its own DocView.
  const [draft, setDraft] = useState<{ raw: string; base: string; hash: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [showProperties, setShowProperties] = useState(false);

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

  const editing = draft !== null;
  const dirty = draft !== null && draft.raw !== draft.base;
  const conflict = dirty && draft.hash !== detail.content_hash;

  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);

  // Someone else changed the note: follow, unless there is something to lose
  if (draft && !dirty && draft.hash !== detail.content_hash) {
    setDraft({ raw: doc.raw, base: doc.raw, hash: detail.content_hash });
  }

  const startEditing = () => {
    setShowProperties(false);
    setDraft({ raw: doc.raw, base: doc.raw, hash: detail.content_hash });
  };

  const save = useCallback(
    async (expectedHash: string) => {
      if (!draft) return;
      setSaving(true);
      setStatusMsg(null);
      try {
        await api.saveRawDoc(doc.path, draft.raw, expectedHash);
        setDraft(null);
        onDirtyChange(false);
        await onRefresh(doc.path);
        setStatusMsg("SAVED");
      } catch (err) {
        setStatusMsg(err instanceof Error ? err.message : "SAVE FAILED");
        // Load their version, so that the choice between both appears
        if (err instanceof ApiError && err.status === 409) await onRefresh(doc.path);
      } finally {
        setSaving(false);
      }
    },
    [doc.path, draft, onDirtyChange, onRefresh]
  );

  useEffect(() => {
    if (statusMsg !== "SAVED") return;
    const timer = setTimeout(() => setStatusMsg(null), 1800);
    return () => clearTimeout(timer);
  }, [statusMsg]);

  useEffect(() => {
    if (!editing) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (dirty && !conflict && !saving) void save(draft.hash);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [conflict, dirty, draft, editing, save, saving]);

  const saveProperties = async (changes: NoteProperties) => {
    try {
      await api.updateProperties(doc.path, changes, detail.content_hash);
      setShowProperties(false);
      setStatusMsg("SAVED");
      await onRefresh(doc.path);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "SAVE FAILED");
    }
  };

  const resolve = async () => {
    try {
      await api.resolve(doc.path);
      await onRefresh(doc.path);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "RESOLVE FAILED");
    }
  };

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
    const consequence = gitEnabled
      ? "Its last committed version can be restored with kovara-cli git restore."
      : "This cannot be undone.";
    if (!window.confirm(`Delete ${doc.path}? ${consequence}`)) return;
    try {
      await api.deleteDoc(doc.path);
      await onRefresh(null);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "DELETE FAILED");
    }
  };

  const renderedHtml = useMemo(() => renderMarkdown(doc.body, allDocs), [doc.body, allDocs]);

  /** The note an element of the text links to, if any. */
  const linkedPath = (element: EventTarget): string | null => {
    const anchor = (element as HTMLElement).closest("a");
    if (!anchor) return null;
    const note = anchor.getAttribute("data-note");
    return note ? decodeURIComponent(note) : notePathOf(anchor.getAttribute("href") ?? "", doc.path);
  };

  const handleMarkdownClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const path = linkedPath(e.target);
    if (!path) return;
    e.preventDefault();
    setHoverPreview(null);
    if (findNote(allDocs, path)) onNavigate(path);
    else setStatusMsg(`NO NOTE ${path}`);
  };

  const handleMarkdownMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    const path = linkedPath(e.target);
    const matched = path ? findNote(allDocs, path) : undefined;
    if (!matched) {
      if (hoverPreview) setHoverPreview(null);
      return;
    }
    const rect = (e.target as HTMLElement).closest("a")!.getBoundingClientRect();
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
                  disabled={!dirty || conflict || saving}
                  onClick={() => draft && void save(draft.hash)}
                >
                  {saving ? "SAVING..." : "SAVE ⌘S"}
                </button>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    if (!dirty || window.confirm("Discard your unsaved changes?")) setDraft(null);
                  }}
                >
                  {dirty ? "DISCARD" : "CLOSE"}
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  className="btn"
                  onClick={startEditing}
                >
                  EDIT
                </button>
                <button
                  type="button"
                  className="btn"
                  aria-expanded={showProperties}
                  onClick={() => setShowProperties((v) => !v)}
                >
                  PROPERTIES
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

        {gone && (
          <div className="concern severe" role="alert">
            <span className="concern-label">GONE</span>
            <span className="concern-text">
              This note was deleted or moved by someone else. Copy your text to keep it.
            </span>
          </div>
        )}
        {conflict && !gone && (
          <div className="concern severe" role="alert">
            <span className="concern-label">CHANGED ELSEWHERE</span>
            <span className="concern-text">
              Someone else saved this note while you were editing. Which text should stay?
            </span>
            <button type="button" className="btn" onClick={startEditing}>
              THEIRS
            </button>
            <button
              type="button"
              className="btn btn-danger"
              disabled={saving}
              onClick={() => void save(detail.content_hash)}
            >
              MINE
            </button>
          </div>
        )}

        {draft ? (
          <div className="editor-wrap">
            <textarea
              className="editor-textarea"
              aria-label="Markdown with frontmatter"
              value={draft.raw}
              onChange={(e) => setDraft({ ...draft, raw: e.target.value })}
              spellCheck={false}
            />
          </div>
        ) : (
          <div className="doc-scroll">
            <article className="doc-article">
              <Concerns
                concerns={detail.concerns}
                onNavigate={onNavigate}
                onResolve={() => void resolve()}
              />
              {showProperties && (
                <PropertiesForm
                  key={detail.content_hash}
                  doc={doc}
                  onSave={saveProperties}
                  onClose={() => setShowProperties(false)}
                />
              )}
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
                    {doc.kind && <span className="stamp">{doc.kind.toUpperCase()}</span>}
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
                    required={pendingVote === "down"}
                    placeholder={
                      pendingVote === "down"
                        ? "What is wrong or outdated? (required)"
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
                <NoteCombobox notes={linkCandidates} value={linkTarget} onChange={setLinkTarget} />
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
                          ev.direction === "down"
                            ? "var(--signal-danger)"
                            : "var(--signal-ok)",
                      }}
                    >
                      {{ up: "+1", down: "-1", resolve: "OK" }[ev.direction]}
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

          <HistoryPanel
            path={doc.path}
            contentHash={detail.content_hash}
            enabled={gitEnabled}
            locked={dirty}
            onRestored={() => onRefresh(doc.path)}
          />
        </aside>
      )}
    </>
  );
}
