import { ArrowUpRight, CheckCircle2, RefreshCw } from "lucide-react";
import type { LintIssue } from "../types";

interface LintViewProps {
  issues: LintIssue[];
  onOpenDoc: (path: string) => void;
  onRefresh: () => void;
}

export function LintView({ issues, onOpenDoc, onRefresh }: LintViewProps) {
  const errors = issues.filter((i) => i.severity === "error");
  const warnings = issues.filter((i) => i.severity === "warning");
  const infos = issues.filter((i) => i.severity === "info");

  return (
    <div className="health-shell">
      <div className="health-inner">
        <div className="health-header">
          <div>
            <h1>Vault Health</h1>
            <div className="muted" style={{ fontFamily: "var(--font-mono)", marginTop: 4 }}>
              {errors.length} {errors.length === 1 ? "error" : "errors"} ·{" "}
              {warnings.length} {warnings.length === 1 ? "warning" : "warnings"} ·{" "}
              {infos.length} info
            </div>
          </div>
          <button type="button" className="btn" onClick={onRefresh}>
            <RefreshCw size={13} />
            Re-run lint
          </button>
        </div>

        {issues.length === 0 ? (
          <div className="empty-state" style={{ paddingTop: 64 }}>
            <CheckCircle2
              size={28}
              strokeWidth={1.5}
              style={{ color: "var(--vote-up)", marginBottom: 10 }}
            />
            <h2>Everything looks clean</h2>
            <p>
              No broken links, downvoted notes needing review, contradictions, or stale
              project origins found.
            </p>
          </div>
        ) : (
          <div className="issue-list">
            {issues.map((issue, idx) => {
              const reasons = Array.isArray(issue.details?.reasons)
                ? (issue.details.reasons as string[])
                : [];
              const isDocPath = Boolean(issue.path && issue.path.endsWith(".md"));

              return (
                <div key={`${issue.code}-${issue.path ?? idx}-${idx}`} className="issue-row">
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
                      <span className={`issue-code ${issue.severity}`}>{issue.code}</span>
                      {issue.path && (
                        <span
                          style={{
                            fontFamily: "var(--font-mono)",
                            fontSize: 12,
                            color: "var(--ink)",
                          }}
                        >
                          {issue.path}
                        </span>
                      )}
                    </div>
                    <div style={{ fontSize: 13.5, color: "var(--ink-secondary)" }}>
                      {issue.message}
                    </div>
                    {reasons.length > 0 && (
                      <div
                        style={{
                          marginTop: 6,
                          fontFamily: "var(--font-mono)",
                          fontSize: 11.5,
                          color: "var(--danger)",
                        }}
                      >
                        Downvote reasons: {reasons.join(" · ")}
                      </div>
                    )}
                    {issue.suggestion && (
                      <div className="muted" style={{ marginTop: 4 }}>
                        → {issue.suggestion}
                      </div>
                    )}
                  </div>

                  {isDocPath && issue.path && (
                    <button
                      type="button"
                      className="btn"
                      onClick={() => onOpenDoc(issue.path!)}
                    >
                      Open <ArrowUpRight size={12} />
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
