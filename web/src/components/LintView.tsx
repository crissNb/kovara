import { useState } from "react";
import { api } from "../api";
import type { LintIssue } from "../types";

interface LintViewProps {
  issues: LintIssue[];
  onOpenDoc: (path: string) => void;
  onRefresh: () => Promise<void>;
}

type SevFilter = "all" | "todo" | "error" | "warning" | "info";

interface Action {
  label: string;
  title: string;
  run: () => Promise<unknown>;
}

/** What settles this finding with one click. Everything else needs the text to be read. */
function actionsFor(issue: LintIssue): Action[] {
  const path = issue.path ?? "";
  const target = String(issue.details.target ?? "");
  const archive: Action = {
    label: "ARCHIVE",
    title: "Keep the note, but out of search results",
    run: () => api.updateProperties(path, { status: "archived" }),
  };
  const replace = async (newer: string, old: string) => {
    await api.supersede(newer, old);
    await api.removeLink(path, target, "contradicts");
  };
  switch (issue.code) {
    case "NEEDS_REVIEW":
    case "DISPUTED":
      return [
        {
          label: "IT IS RIGHT",
          title: "I checked it: settle all open downvotes",
          run: () => api.resolve(path),
        },
        archive,
      ];
    case "STALE_UNVERIFIED":
      return [
        {
          label: "STILL TRUE",
          title: "I checked it: vote it up",
          run: () => api.vote(path, "up", "Still true"),
        },
        archive,
      ];
    case "LOW_UTILITY_NOISE":
      return [archive];
    case "CONTRADICTION":
      return [
        {
          label: "THIS HOLDS",
          title: `${path} replaces ${target}`,
          run: () => replace(path, target),
        },
        {
          label: "OTHER HOLDS",
          title: `${target} replaces ${path}`,
          run: () => replace(target, path),
        },
      ];
    case "SUPERSEDED_ACTIVE":
      return [
        {
          label: "MARK REPLACED",
          title: "Give the older note the status superseded",
          run: () => api.supersede(String(issue.details.superseded_by), path),
        },
      ];
    case "BROKEN_LINK":
      if (issue.details.type === "wikilink") return [];
      return [
        {
          label: "UNLINK",
          title: `Remove the relation to ${target}`,
          run: () => api.removeLink(path, target, String(issue.details.type)),
        },
      ];
    case "EMPTY_DIR":
      return [
        {
          label: "REMOVE",
          title: "Remove all empty folders",
          run: () => api.pruneFolders(),
        },
      ];
    default:
      return [];
  }
}

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

export function LintView({ issues, onOpenDoc, onRefresh }: LintViewProps) {
  const [filter, setFilter] = useState<SevFilter>("all");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async (action: Action) => {
    setBusy(true);
    setError(null);
    try {
      await action.run();
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "That did not work");
    } finally {
      setBusy(false);
    }
  };

  const errors = issues.filter((i) => i.severity === "error");
  const warnings = issues.filter((i) => i.severity === "warning");
  const infos = issues.filter((i) => i.severity === "info");

  const visible =
    filter === "all"
      ? issues
      : filter === "todo"
        ? issues.filter((i) => actionsFor(i).length > 0)
        : issues.filter((i) => i.severity === filter);

  const statusText =
    errors.length > 0
      ? "FAIL"
      : warnings.length > 0
        ? "REVIEW"
        : "NOMINAL";

  const statusColor =
    errors.length > 0
      ? "var(--signal-danger)"
      : warnings.length > 0
        ? "var(--signal-warn)"
        : "var(--signal-ok)";

  return (
    <div className="audit-shell">
      <div className="audit-inner">
        <div className="audit-kpi-strip">
          <div className="audit-kpi">
            <div className="audit-kpi-label">ERRORS</div>
            <div
              className="audit-kpi-val"
              style={{ color: errors.length > 0 ? "var(--signal-danger)" : "var(--ink)" }}
            >
              {pad2(errors.length)}
            </div>
          </div>
          <div className="audit-kpi">
            <div className="audit-kpi-label">WARNINGS</div>
            <div
              className="audit-kpi-val"
              style={{ color: warnings.length > 0 ? "var(--signal-warn)" : "var(--ink)" }}
            >
              {pad2(warnings.length)}
            </div>
          </div>
          <div className="audit-kpi">
            <div className="audit-kpi-label">INFO</div>
            <div className="audit-kpi-val">{pad2(infos.length)}</div>
          </div>
          <div className="audit-kpi">
            <div className="audit-kpi-label">INTEGRITY</div>
            <div className="audit-kpi-val" style={{ color: statusColor }}>
              {statusText}
            </div>
          </div>
        </div>

        <div className="audit-bar">
          <div style={{ display: "inline-flex", gap: 4 }}>
            {(["all", "todo", "error", "warning", "info"] as const).map((s) => (
              <button
                key={s}
                type="button"
                className={`mode-btn ${filter === s ? "active" : ""}`}
                onClick={() => setFilter(s)}
              >
                {s === "todo" ? "QUICK FIXES" : s.toUpperCase()}
              </button>
            ))}
          </div>
          {error && <span className="rail-empty error">{error}</span>}
          <button type="button" className="btn" onClick={() => void onRefresh()}>
            RE-RUN AUDIT
          </button>
        </div>

        {issues.length === 0 ? (
          <div className="verified-stamp-box">
            <div
              className="mono"
              style={{
                fontSize: 12,
                fontWeight: 600,
                letterSpacing: "0.08em",
                color: "var(--signal-ok)",
                marginBottom: 10,
              }}
            >
              00 ISSUES — VAULT INTEGRITY VERIFIED
            </div>
            <div className="mono muted" style={{ lineHeight: 1.8 }}>
              ✓ WIKILINK &amp; RELATION TARGET RESOLUTION<br />
              ✓ FRONTMATTER SCHEMA &amp; PROJECT SCOPE BINDINGS<br />
              ✓ CONTRADICTION &amp; SUPERSESSION GRAPH CHECK<br />
              ✓ VOTE REVIEW THRESHOLDS &amp; DUPLICATE OVERLAP
            </div>
          </div>
        ) : visible.length === 0 ? (
          <div className="muted mono" style={{ padding: "24px 4px" }}>
            00 FINDINGS IN THIS SEVERITY BUCKET.
          </div>
        ) : (
          <div>
            {visible.map((issue, idx) => {
              const reasons = Array.isArray(issue.details?.reasons)
                ? (issue.details.reasons as string[])
                : [];
              const isDocPath = Boolean(issue.path && issue.path.endsWith(".md"));

              return (
                <div
                  key={`${issue.code}-${issue.path ?? idx}-${idx}`}
                  className="audit-row"
                >
                  <span className={`audit-sev ${issue.severity}`}>
                    {issue.severity}
                  </span>
                  <span className="audit-code">{issue.code}</span>
                  <div style={{ minWidth: 0 }}>
                    {issue.path && (
                      <div className="mono" style={{ fontSize: 11.5, marginBottom: 3 }}>
                        {issue.path}
                      </div>
                    )}
                    <div style={{ fontSize: 13, color: "var(--ink-secondary)" }}>
                      {issue.message}
                    </div>
                    {reasons.length > 0 && (
                      <div
                        className="mono"
                        style={{
                          marginTop: 5,
                          fontSize: 11,
                          color: "var(--signal-danger)",
                        }}
                      >
                        REASONS: {reasons.join(" · ")}
                      </div>
                    )}
                    {issue.suggestion && (
                      <div className="muted" style={{ marginTop: 3 }}>
                        → {issue.suggestion}
                      </div>
                    )}
                  </div>
                  <div className="audit-actions">
                    {actionsFor(issue).map((action) => (
                      <button
                        key={action.label}
                        type="button"
                        className="btn"
                        title={action.title}
                        disabled={busy}
                        onClick={() => void run(action)}
                      >
                        {action.label}
                      </button>
                    ))}
                    {isDocPath && issue.path && (
                      <button
                        type="button"
                        className="btn"
                        onClick={() => onOpenDoc(issue.path!)}
                      >
                        OPEN ↗
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
