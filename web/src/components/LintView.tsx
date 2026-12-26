import { useState } from "react";
import type { LintIssue } from "../types";

interface LintViewProps {
  issues: LintIssue[];
  onOpenDoc: (path: string) => void;
  onRefresh: () => void;
}

type SevFilter = "all" | "error" | "warning" | "info";

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

export function LintView({ issues, onOpenDoc, onRefresh }: LintViewProps) {
  const [filter, setFilter] = useState<SevFilter>("all");

  const errors = issues.filter((i) => i.severity === "error");
  const warnings = issues.filter((i) => i.severity === "warning");
  const infos = issues.filter((i) => i.severity === "info");

  const visible =
    filter === "all" ? issues : issues.filter((i) => i.severity === filter);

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
            {(["all", "error", "warning", "info"] as const).map((s) => (
              <button
                key={s}
                type="button"
                className={`mode-btn ${filter === s ? "active" : ""}`}
                onClick={() => setFilter(s)}
              >
                {s.toUpperCase()}
              </button>
            ))}
          </div>
          <button type="button" className="btn" onClick={onRefresh}>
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
                  <div>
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
