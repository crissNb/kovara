import { useEffect, useState } from "react";
import { api } from "../api";
import type { NoteVersion } from "../types";

interface HistoryPanelProps {
  path: string;
  contentHash: string;
  enabled: boolean;
  locked: boolean; // while there are unsaved changes
  onRestored: () => Promise<void>;
}

function Diff({ text }: { text: string }) {
  const lines = text.split("\n");
  const start = lines.findIndex((line) => line.startsWith("@@"));
  return (
    <pre className="diff">
      {lines.slice(Math.max(0, start)).map((line, i) => {
        const kind = { "+": "added", "-": "removed", "@": "place" }[line[0]] ?? "";
        return (
          <span key={i} className={kind}>
            {line}
            {"\n"}
          </span>
        );
      })}
    </pre>
  );
}

export function HistoryPanel({ path, contentHash, enabled, locked, onRestored }: HistoryPanelProps) {
  const [versions, setVersions] = useState<NoteVersion[]>([]);
  const [shown, setShown] = useState<{ version: NoteVersion; diff: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let current = true;
    api
      .getHistory(path)
      .then((found) => current && setVersions(found))
      .catch((err: Error) => current && setError(err.message));
    return () => {
      current = false;
    };
  }, [path, contentHash, enabled]);

  const show = async (version: NoteVersion) => {
    try {
      const { diff } = await api.previewRestore(path, version.sha);
      setShown({ version, diff });
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load this version");
    }
  };

  const restore = async (version: NoteVersion) => {
    try {
      await api.restore(path, version.sha);
      setShown(null);
      await onRestored();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to restore this version");
    }
  };

  return (
    <div>
      <div className="rail-section-head">
        <h3 className="rail-heading">
          04 HISTORY{enabled ? ` · ${String(versions.length).padStart(2, "0")}` : ""}
        </h3>
      </div>
      <div className="ledger-list">
        {!enabled && (
          <div className="rail-empty">
            OFF. RUN <code>kovara-cli git init</code> TO KEEP EARLIER VERSIONS.
          </div>
        )}
        {error && <div className="rail-empty error">{error}</div>}
        {versions.map((version) => (
          <div key={version.sha} className="ledger-row">
            <span className="ledger-arrow">◷</span>
            <button type="button" className="ledger-btn" onClick={() => void show(version)}>
              <span className="ledger-title">{version.subject}</span>
              <span className="ledger-sub">
                {version.date.slice(0, 16).replace("T", " ")} · {version.short_sha}
              </span>
            </button>
          </div>
        ))}
      </div>

      {shown && (
        <div className="modal-backdrop" onClick={() => setShown(null)}>
          <div
            className="modal-box"
            role="dialog"
            aria-modal="true"
            aria-label="Earlier version"
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => e.key === "Escape" && setShown(null)}
          >
            <div className="modal-header">
              <h2>
                {shown.version.short_sha} · {shown.version.date.slice(0, 10)}
              </h2>
              <button type="button" autoFocus className="btn btn-ghost" onClick={() => setShown(null)}>
                ×
              </button>
            </div>
            <div className="diff-body">
              {shown.diff ? (
                <>
                  <p>Restoring this version changes the note like this:</p>
                  <Diff text={shown.diff} />
                </>
              ) : (
                <p>This version is the same as the note is now.</p>
              )}
              {locked && <p>Save or discard your changes before you restore a version.</p>}
              <div className="form-actions">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!shown.diff || locked}
                  onClick={() => void restore(shown.version)}
                >
                  RESTORE THIS VERSION
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
