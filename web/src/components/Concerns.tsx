import type { Concern } from "../types";

interface ConcernsProps {
  concerns: Concern[];
  onNavigate: (path: string) => void;
  onResolve: () => void;
}

const LABELS: Record<Concern["kind"], string> = {
  team: "TEAM NOTE",
  frontmatter: "BROKEN FRONTMATTER",
  superseded: "SUPERSEDED",
  inactive: "NOT CURRENT",
  dependency: "OUTDATED DEPENDENCY",
  code: "CODE CHANGED",
  contradicts: "CONTRADICTION",
  needs_review: "NEEDS REVIEW",
  disputed: "DISPUTED",
};

const SEVERE = new Set<Concern["kind"]>(["frontmatter", "contradicts", "needs_review"]);

/** Banners that say why to double-check the note. */
export function Concerns({ concerns, onNavigate, onResolve }: ConcernsProps) {
  return concerns.map((concern) => (
    <div
      key={concern.text}
      role="note"
      className={`concern ${SEVERE.has(concern.kind) ? "severe" : ""}`}
    >
      <span className="concern-label">{LABELS[concern.kind]}</span>
      <span className="concern-text">
        {concern.text}
        {concern.targets.map((path) => (
          <button key={path} type="button" className="trail-btn" onClick={() => onNavigate(path)}>
            {path} ↗
          </button>
        ))}
      </span>
      {(concern.kind === "needs_review" || concern.kind === "disputed") && (
        <button
          type="button"
          className="btn"
          title="The note is right now: settle all open downvotes"
          onClick={onResolve}
        >
          RESOLVE
        </button>
      )}
    </div>
  ));
}
