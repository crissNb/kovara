"""Vault health checks and maintenance linter for Kovara."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from kovara.code_refs import stale_code_refs
from kovara.graph import links_between
from kovara.ledger import read_ledger
from kovara.lifecycle import days_overdue, days_since_check, outdated_notes, supersession_cycles
from kovara.markdown import is_folder_note, relative_dates
from kovara.models import KnowledgeDoc, LintIssue
from kovara.secret_guard import find_secrets
from kovara.usage import UsageLog
from kovara.vault import Vault
from kovara.vote_state import VoteLedger
from kovara.voting import VoteStore
from kovara.workspace import detect_workspace

_WORD_RE = re.compile(r"\w+", re.UNICODE)
_SIMILAR_FROM = 0.65
_MIN_WORDS_TO_COMPARE = 3
_MAX_LINES = 200
_USAGE_DAYS = 90
_NOISE_FROM = 10  # searches
_STOPWORDS = {"a", "an", "and", "for", "in", "of", "on", "or", "the", "to", "with"}


def _token_set(text: str) -> set[str]:
    return {
        t.lower()
        for t in _WORD_RE.findall(text)
        if len(t) >= 3 and t.lower() not in _STOPWORDS
    }


def _overlap(a: set[str], b: set[str]) -> float:
    shared = len(a & b)
    return shared / (len(a) + len(b) - shared)


def _similar_pairs(sets: list[set[str]], threshold: float) -> list[tuple[int, int]]:
    """All pairs whose Jaccard overlap reaches ``threshold``, without comparing every pair.

    Prefix filtering (Bayardo et al., WWW 2007): two sets that similar must share one of their
    rarest words, so only sets that do are compared. The result is exact.
    """
    frequency = Counter(word for words in sets for word in words)
    by_word: dict[str, list[int]] = defaultdict(list)
    pairs: list[tuple[int, int]] = []
    for i, words in enumerate(sets):
        rarest = sorted(words, key=lambda word: (frequency[word], word))
        rarest = rarest[: len(words) - math.ceil(threshold * len(words) - 1e-9) + 1]
        size = len(words)
        candidates = {j for word in rarest for j in by_word[word]}
        pairs += [
            (j, i)
            for j in candidates
            if threshold * size <= len(sets[j]) <= size / threshold  # cheap, and rules out many
            and _overlap(sets[j], words) >= threshold
        ]
        for word in rarest:
            by_word[word].append(i)
    return sorted(pairs)


class VaultLinter:
    """Single-pass O(N) auditor for links, votes, staleness, scope, and duplicates."""

    def __init__(self, vault: Vault, votes: VoteStore | None = None) -> None:
        self.vault = vault
        self.votes = votes or VoteStore(vault)
        self.usage = UsageLog(vault.config)

    def _outdated_dependencies(self, docs: list[KnowledgeDoc]) -> list[LintIssue]:
        """Notes built on something that no longer holds, and notes that replace each other."""
        edges = [(d.path, r.type, r.target) for d in docs for r in d.relations]
        cycles = supersession_cycles([(s, t) for s, kind, t in edges if kind == "supersedes"])
        issues = [
            LintIssue(
                code="SUPERSESSION_CYCLE",
                severity="error",
                path=path,
                message="This note supersedes itself through other notes, so none counts as newest.",
                suggestion="Remove the supersedes relation from the older note.",
            )
            for path in cycles
        ]
        problems = outdated_notes(docs, edges, {d.path for d in docs}.__contains__)
        issues += [
            LintIssue(
                code="STALE_DEPENDENCY",
                severity="warning",
                path=doc.path,
                message=f"Depends on {rel.target}, which is {problems[rel.target]}.",
                suggestion="Check whether this note still holds, then update it or its dependency.",
                details={"target": rel.target, "problem": problems[rel.target]},
            )
            for doc in docs
            for rel in doc.relations
            if rel.type == "depends_on" and rel.target in problems
        ]
        return issues

    @staticmethod
    def _ledger_drift(doc: KnowledgeDoc, ledger: VoteLedger) -> list[LintIssue]:
        events = [e.direction for e in ledger.of(doc.path, doc.id)]
        in_note = {"up": doc.votes.up, "down": doc.votes.down}
        in_ledger = {direction: events.count(direction) for direction in in_note}
        if not events or in_note == in_ledger:
            return []
        return [
            LintIssue(
                code="VOTE_LEDGER_DRIFT",
                severity="info",
                path=doc.path,
                message=(
                    f"The note counts +{in_note['up']}/-{in_note['down']} votes, the vote history "
                    f"+{in_ledger['up']}/-{in_ledger['down']}."
                ),
                suggestion=(
                    "Expected if votes were cast on another computer or the note was restored. "
                    "If the counts were edited by mistake, correct `votes:` in the note."
                ),
                details={"note": in_note, "ledger": in_ledger},
            )
        ]

    def _utility(self, docs: list[KnowledgeDoc]) -> list[LintIssue]:
        """Notes that searches keep returning although nobody ever opens them.

        Few searches say little about a note (https://arxiv.org/abs/2505.16067, section 4), and
        counts from before the last edit say nothing about it as it is now.
        """
        daily: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
        for day, path, found, opened in self.usage.daily(_USAGE_DAYS):
            daily[path].append((day, found, opened))
        issues: list[LintIssue] = []
        for doc in docs:
            edited = (doc.updated_at or "")[:10]
            counts = [(found, opened) for day, found, opened in daily[doc.path] if day >= edited]
            found, opened = (sum(column) for column in zip(*counts, strict=True)) if counts else (0, 0)
            if found < _NOISE_FROM or opened or doc.votes.up or doc.pinned or doc.status != "active":
                continue
            issues.append(
                LintIssue(
                    code="LOW_UTILITY_NOISE",
                    severity="info",
                    path=doc.path,
                    message=(
                        f"{found} searches in the last {_USAGE_DAYS} days found this note, but "
                        "nobody opened or upvoted it."
                    ),
                    suggestion=(
                        "Make title and summary more specific, merge it, or archive it. Fine as it "
                        "is if the summary alone gives the answer."
                    ),
                    details={"found": found, "opened": opened},
                )
            )
        return issues

    def run(self) -> list[LintIssue]:
        issues: list[LintIssue] = []
        docs = self.vault.list_docs()

        # Single O(N) graph pass instead of O(N^2) per-doc disk rescans
        outgoing_map, incoming_map, ambiguous_links = links_between(docs)

        title_buckets: dict[str, list[str]] = defaultdict(list)
        still_active = {d.path for d in docs if d.status == "active"}
        dir_counts: dict[str, int] = defaultdict(int)
        ledger = VoteLedger(read_ledger(self.votes.log_path))

        workspace = detect_workspace()
        stale_days = self.vault.config.freshness.stale_days

        for src_path, raw_target, candidates in ambiguous_links:
            issues.append(
                LintIssue(
                    code="AMBIGUOUS_LINK",
                    severity="warning",
                    path=src_path,
                    message=(
                        f"Unqualified link '{raw_target}' matches multiple notes: "
                        f"{', '.join(candidates)}"
                    ),
                    suggestion="Qualify the link with its full vault-relative path.",
                    details={"target": raw_target, "candidates": candidates},
                )
            )

        for doc in docs:
            dir_counts[doc.directory] += 1
            title_buckets[doc.title.strip().lower()].append(doc.path)

            for problem in doc.frontmatter_issues:
                where = f" (line {problem.line}, column {problem.column})" if problem.line else ""
                issues.append(
                    LintIssue(
                        code="MALFORMED_FRONTMATTER",
                        severity="error",
                        path=doc.path,
                        message=f"Frontmatter problem{where}: {problem.message}",
                        suggestion=(
                            "Fix the YAML by hand; Kovara refuses to rewrite this note until then."
                            if problem.fatal
                            else "Correct the value; until then it is ignored but kept as written."
                        ),
                        details={"line": problem.line, "column": problem.column},
                    )
                )

            for secret in find_secrets(doc.raw):
                issues.append(
                    LintIssue(
                        code="SECRET_DETECTED",
                        severity="error",
                        path=doc.path,
                        message=f"Possible {secret.label} on line {secret.line}.",
                        suggestion="Rotate the credential, then remove it from the note.",
                        details={"line": secret.line},
                    )
                )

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

            if (lines := len(doc.body.strip().splitlines())) > _MAX_LINES:
                issues.append(
                    LintIssue(
                        code="VERBOSE_NOTE",
                        severity="info",
                        path=doc.path,
                        message=f"{lines} lines long.",
                        suggestion=(
                            "Agents read it in parts and may miss something. Shorten it, or split "
                            "it into notes about one topic each and link them with part_of."
                        ),
                        details={"lines": lines},
                    )
                )

            if dates := relative_dates(doc.body):
                before = len(doc.raw.splitlines()) - len(doc.body.splitlines())
                found = [{"line": line + before, "text": text} for line, text in dates]
                written = (doc.created_at or "")[:10]
                changed = (doc.updated_at or "")[:10]
                when = f"on {written}" if written == changed else f"from {written} to {changed}"
                shown = ", ".join(f"{f['text']!r} (line {f['line']})" for f in found[:3])
                issues.append(
                    LintIssue(
                        code="RELATIVE_DATE",
                        severity="info",
                        path=doc.path,
                        message=f"Says {shown}; the note was written {when}.",
                        suggestion="Replace it with the date, a later reader cannot tell when it was.",
                        details={"found": found},
                    )
                )

            # 2. Downvoted / disputed
            reasons = self.votes.assess(doc, ledger).reasons
            issues += self._ledger_drift(doc, ledger)
            if doc.votes.needs_review:
                issues.append(
                    LintIssue(
                        code="NEEDS_REVIEW",
                        severity="warning",
                        path=doc.path,
                        message=(
                            f"Downvoted ({doc.votes.up} up / {doc.votes.down} down); "
                            "verify accuracy, update, or remove."
                        ),
                        suggestion=(
                            "Inspect vote history and revise this note, then run "
                            f"`kovara-cli resolve {doc.path}`, or supersede it."
                        ),
                        details={"votes": doc.votes.model_dump(), "reasons": reasons[:5]},
                    )
                )
            elif doc.votes.disputed:
                issues.append(
                    LintIssue(
                        code="DISPUTED",
                        severity="info",
                        path=doc.path,
                        message=(
                            f"Received an unrefuted downvote "
                            f"({doc.votes.up} up / {doc.votes.down} down)."
                        ),
                        suggestion=(
                            "Check the claim. Upvote the note if it is right as it is; otherwise "
                            f"correct it and run `kovara-cli resolve {doc.path}`."
                        ),
                        details={"votes": doc.votes.model_dump(), "reasons": reasons[:5]},
                    )
                )

            # 3. Staleness check (exempt pinned preferences/invariants)
            if days_overdue(doc, stale_days) > 0:
                age_days = int(days_since_check(doc))
                issues.append(
                    LintIssue(
                        code="STALE_UNVERIFIED",
                        severity="info",
                        path=doc.path,
                        message=f"Not verified for {age_days} days.",
                        suggestion="Re-verify and upvote, update content, or mark pinned: true.",
                        details={"age_days": age_days},
                    )
                )
            issues += [
                LintIssue(
                    code="STALE_CODE_REF",
                    severity="warning",
                    path=doc.path,
                    message=f"{ref.describe()}.",
                    suggestion=(
                        "Compare the note with the code, then update it, or vote it up in that "
                        "repository if it still holds."
                    ),
                    details={"code_ref": ref.path, "problem": ref.problem},
                )
                for ref in stale_code_refs(doc, workspace)
            ]

            # 4. Project scope bindings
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
                            suggestion=(
                                "Run `kovara-cli update <path> --refresh-origin --cwd <new folder>`, "
                                "or set scope: global."
                            ),
                            details={"origin_path": doc.origin.path},
                        )
                    )

            # 5. Relations & inline links
            for edge in outgoing_map.get(doc.path, []):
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
                if edge.type == "supersedes" and edge.exists and edge.target in still_active:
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

        # 6. Duplicate titles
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

        # 7. Near-duplicate title+summary overlap (SIMILAR_DOCS)
        described = [
            (d, words)
            for d in docs
            if len(words := _token_set(f"{d.title} {d.summary}")) >= _MIN_WORDS_TO_COMPARE
        ]
        for i, j in _similar_pairs([words for _, words in described], _SIMILAR_FROM):
            (first, words), (second, other_words) = described[i], described[j]
            if first.title.strip().lower() == second.title.strip().lower():
                continue  # reported as DUPLICATE_TITLE
            overlap = _overlap(words, other_words)
            issues.append(
                LintIssue(
                    code="SIMILAR_DOCS",
                    severity="info",
                    path=first.path,
                    message=f"High topic overlap ({int(overlap * 100)}%) with {second.path}.",
                    suggestion="Consider merging or cross-linking these notes.",
                    details={"other": second.path, "overlap": round(overlap, 2)},
                )
            )

        # 8. Isolated orphan notes
        if len(docs) >= 4:
            for doc in docs:
                out_valid = sum(1 for e in outgoing_map.get(doc.path, []) if e.exists)
                in_valid = len(incoming_map.get(doc.path, []))
                if (
                    out_valid == 0
                    and in_valid == 0
                    and dir_counts.get(doc.directory, 0) <= 1
                    and not is_folder_note(doc.path)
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

        issues += self._outdated_dependencies(docs)
        issues += self._utility(docs)

        for link in self.vault.external_symlinks():
            issues.append(
                LintIssue(
                    code="EXTERNAL_SYMLINK",
                    severity="warning",
                    path=link,
                    message="Symlink skipped: it points outside the vault or at a directory.",
                    suggestion="Copy the content into the vault or remove the link.",
                )
            )

        # 9. Empty directories left inside vault
        issues += [
            LintIssue(
                code="EMPTY_DIR",
                severity="info",
                path=folder,
                message=f"Empty directory in vault: {folder}",
                suggestion="Run `kovara-cli prune` to remove unused empty folders.",
            )
            for folder in self.vault.empty_dirs()
        ]

        severity_order = {"error": 0, "warning": 1, "info": 2}
        issues.sort(key=lambda i: (severity_order[i.severity], i.code, i.path or ""))
        return issues
