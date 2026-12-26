"""Vault health checks and maintenance linter for Kovara."""

from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path

from kovara.graph import KnowledgeGraph
from kovara.models import LintIssue
from kovara.vault import Vault
from kovara.voting import VoteStore


class VaultLinter:
    """Audits a Kovara vault for broken links, downvoted docs, contradictions, and drift."""

    def __init__(self, vault: Vault, votes: VoteStore | None = None) -> None:
        self.vault = vault
        self.votes = votes or VoteStore(vault)
        self.graph = KnowledgeGraph(vault)

    def run(self) -> list[LintIssue]:
        issues: list[LintIssue] = []
        docs = self.vault.list_docs()

        title_buckets: dict[str, list[str]] = defaultdict(list)
        incoming_counts: dict[str, int] = {d.path: 0 for d in docs}
        outgoing_counts: dict[str, int] = {d.path: 0 for d in docs}
        dir_counts: dict[str, int] = defaultdict(int)

        recent_downvotes: dict[str, list[str]] = defaultdict(list)
        for ev in self.votes.history(limit=500):
            if ev.direction == "down" and ev.reason:
                recent_downvotes[ev.path].append(ev.reason)

        for doc in docs:
            dir_counts[doc.directory] += 1
            title_buckets[doc.title.strip().lower()].append(doc.path)

            # 1. Missing summary
            if not doc.summary:
                issues.append(
                    LintIssue(
                        code="MISSING_SUMMARY",
                        severity="info",
                        path=doc.path,
                        message="Document has no frontmatter summary.",
                        suggestion="Add a concise 1-sentence summary for cleaner search_kb results.",
                    )
                )

            # 2. Downvoted / needs review
            if doc.votes.needs_review:
                reasons = recent_downvotes.get(doc.path, [])[:5]
                issues.append(
                    LintIssue(
                        code="NEEDS_REVIEW",
                        severity="warning",
                        path=doc.path,
                        message=(
                            f"Downvoted ({doc.votes.up} up / {doc.votes.down} down); "
                            "verify accuracy, update, or remove."
                        ),
                        suggestion="Inspect vote history and revise or supersede this note.",
                        details={"votes": doc.votes.model_dump(), "reasons": reasons},
                    )
                )

            # 3. Unbound project scope
            if doc.scope == "project":
                has_binding = bool(doc.applies_to) or (
                    doc.origin is not None
                    and any((doc.origin.repo, doc.origin.root_commit, doc.origin.path))
                )
                if not has_binding:
                    issues.append(
                        LintIssue(
                            code="UNBOUND_PROJECT_SCOPE",
                            severity="error",
                            path=doc.path,
                            message="Project-scoped doc has no origin or applies_to binding.",
                            suggestion=(
                                "Set scope to global or bind applies_to / origin.repo so it can match."
                            ),
                        )
                    )
                elif (
                    not doc.applies_to
                    and doc.origin
                    and not doc.origin.repo
                    and not doc.origin.root_commit
                    and doc.origin.path
                    and not Path(doc.origin.path).expanduser().exists()
                ):
                    issues.append(
                        LintIssue(
                            code="STALE_ORIGIN_PATH",
                            severity="warning",
                            path=doc.path,
                            message=(
                                f"Non-git project origin path no longer exists: {doc.origin.path}"
                            ),
                            suggestion="Update applies_to/origin or promote note to scope: global.",
                            details={"origin_path": doc.origin.path},
                        )
                    )

            # 4. Relations & inline links
            rels = self.graph.relations_for(doc.path, depth=1)
            for edge in rels.outgoing:
                if not edge.exists:
                    issues.append(
                        LintIssue(
                            code="BROKEN_LINK",
                            severity="error",
                            path=doc.path,
                            message=f"Broken {edge.type} link to missing note: {edge.target}",
                            suggestion="Create the target note, fix the path, or remove the link.",
                            details={"target": edge.target, "type": edge.type},
                        )
                    )
                else:
                    outgoing_counts[doc.path] += 1
                    incoming_counts[edge.target] = incoming_counts.get(edge.target, 0) + 1

                if edge.type == "contradicts" and edge.exists:
                    issues.append(
                        LintIssue(
                            code="CONTRADICTION",
                            severity="warning",
                            path=doc.path,
                            message=f"Marked as contradicting {edge.target}.",
                            suggestion="Reconcile both notes and replace with supersedes or update.",
                            details={"target": edge.target, "note": edge.note},
                        )
                    )
                if edge.type == "supersedes" and edge.exists:
                    issues.append(
                        LintIssue(
                            code="SUPERSEDED_ACTIVE",
                            severity="info",
                            path=edge.target,
                            message=f"Superseded by {doc.path}.",
                            suggestion="Review whether this older note can be pruned or merged.",
                            details={"superseded_by": doc.path},
                        )
                    )

        # 5. Duplicate titles
        for paths in title_buckets.values():
            if len(paths) > 1:
                for p in paths:
                    others = [o for o in paths if o != p]
                    issues.append(
                        LintIssue(
                            code="DUPLICATE_TITLE",
                            severity="warning",
                            path=p,
                            message=f"Duplicate title also used by: {', '.join(others)}",
                            suggestion="Clarify titles or consolidate overlapping notes.",
                            details={"duplicates": others},
                        )
                    )

        # 6. Isolated orphan notes (no links AND lone file in its directory, only when vault >= 4)
        if len(docs) >= 4:
            for doc in docs:
                if (
                    incoming_counts.get(doc.path, 0) == 0
                    and outgoing_counts.get(doc.path, 0) == 0
                    and dir_counts.get(doc.directory, 0) <= 1
                ):
                    issues.append(
                        LintIssue(
                            code="ORPHAN_DOC",
                            severity="info",
                            path=doc.path,
                            message="Isolated note with no relations and no sibling notes.",
                            suggestion="Link it to related concepts or place it near adjacent notes.",
                        )
                    )

        # 7. Empty directories left inside vault
        if self.vault.root.is_dir():
            for dirpath, dirnames, filenames in os.walk(self.vault.root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                visible_files = [f for f in filenames if not f.startswith(".")]
                cur = Path(dirpath)
                if cur != self.vault.root and not dirnames and not visible_files:
                    rel = cur.relative_to(self.vault.root).as_posix()
                    issues.append(
                        LintIssue(
                            code="EMPTY_DIR",
                            severity="info",
                            path=rel,
                            message=f"Empty directory in vault: {rel}",
                            suggestion="Remove unused directory or add notes inside it.",
                        )
                    )

        severity_order = {"error": 0, "warning": 1, "info": 2}
        issues.sort(key=lambda i: (severity_order[i.severity], i.code, i.path or ""))
        return issues
