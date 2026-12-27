"""Hierarchical Markdown vault operations.

Directories are never hardcoded: the vault starts empty and parent folders are
created organically when knowledge notes are added.
"""

from __future__ import annotations

import difflib
import os
import posixpath
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from kovara.config import KovaraConfig
from kovara.git_vault import VaultGit
from kovara.ledger import migrate_ledger_path
from kovara.locking import vault_file_lock
from kovara.markdown import (
    FrontmatterError,
    atomic_write_text,
    normalize_dir_path,
    normalize_doc_path,
    parse_markdown,
    rewrite_links_in_body,
    rewrite_outgoing_relative_links,
    serialize_markdown,
    utc_now_iso,
)
from kovara.models import (
    AdjacentEntry,
    AdjacentResult,
    FrontmatterIssue,
    KnowledgeDoc,
    Origin,
    Relation,
    RelationType,
    Scope,
    TreeNode,
    Votes,
)


class DocNotFoundError(FileNotFoundError):
    """Raised when a requested knowledge document does not exist."""


class DocExistsError(FileExistsError):
    """Raised when creating a document that already exists without overwrite."""


@dataclass(slots=True)
class MoveReport:
    """Everything a move touched besides the note itself."""

    doc: KnowledgeDoc
    rewritten_backlinks: list[str]
    migrated_votes: int = 0


def _verbatim_head(doc: KnowledgeDoc) -> str | None:
    """Raw frontmatter of a note that cannot be re-serialized, or None for a healthy note."""
    issue = doc.fatal_issue
    if issue is None:
        return None
    if "UTF-8" in issue.message:
        raise FrontmatterError(doc.path, issue)
    return doc.raw.removesuffix(doc.body) if doc.body else doc.raw


class Vault:
    """Manages plain-text Markdown knowledge documents on disk."""

    def __init__(self, config: KovaraConfig) -> None:
        self.config = config
        self.root = config.vault_dir
        self.git = VaultGit(config)

    def ensure_root(self) -> None:
        self.config.ensure_dirs()

    def resolve_fs_path(self, doc_path: str) -> Path:
        norm = normalize_doc_path(doc_path)
        full = (self.root / norm).resolve()
        root_resolved = self.root.resolve()
        if full != root_resolved and root_resolved not in full.parents:
            raise ValueError(f"Path escapes vault root: {doc_path!r}")
        return full

    def exists(self, doc_path: str) -> bool:
        try:
            return self.resolve_fs_path(doc_path).is_file()
        except ValueError:
            return False

    def resolve_ref(self, raw_ref: str) -> tuple[str | None, list[str]]:
        """Resolve an exact path or unambiguous stem; otherwise return fuzzy suggestions.

        Returns ``(resolved_path, candidates)``.
        """
        norm = normalize_doc_path(raw_ref)
        if self.exists(norm):
            return norm, []

        all_paths = self.iter_doc_paths()
        if not all_paths:
            return None, []

        # Case-insensitive exact path match
        lower_map = {p.lower(): p for p in all_paths}
        if norm.lower() in lower_map:
            return lower_map[norm.lower()], []

        # Stem match (normalize '-' and '_' to match natural agent phrasing)
        def _canon_stem(p: str) -> str:
            return p.rsplit("/", 1)[-1].removesuffix(".md").lower().replace("_", "-")

        wanted_stem = _canon_stem(norm)
        stem_matches = [p for p in all_paths if _canon_stem(p) == wanted_stem]
        if len(stem_matches) == 1:
            return stem_matches[0], []
        if len(stem_matches) > 1:
            return None, stem_matches[:5]

        # Fuzzy close matches on full path and stem
        norm_key = norm.removesuffix(".md").lower()
        scored: list[tuple[float, str]] = []
        for p in all_paths:
            p_no_ext = p.removesuffix(".md").lower()
            stem_key = _canon_stem(p)
            r1 = difflib.SequenceMatcher(None, norm_key, p_no_ext).ratio()
            r2 = difflib.SequenceMatcher(None, wanted_stem, stem_key).ratio()
            best = max(r1, r2)
            if wanted_stem in p_no_ext:
                best = max(best, 0.78)
            if best >= 0.58:
                scored.append((best, p))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return None, [p for _, p in scored[:5]]

    def read(self, doc_path: str) -> KnowledgeDoc:
        norm = normalize_doc_path(doc_path)
        fs_path = self.resolve_fs_path(norm)
        if not fs_path.is_file():
            raise DocNotFoundError(f"Knowledge document not found: {norm}")
        data = fs_path.read_bytes()
        try:
            return parse_markdown(norm, data.decode("utf-8").replace("\r\n", "\n"))
        except UnicodeDecodeError as exc:
            doc = parse_markdown(norm, data.decode("utf-8", errors="replace"))
            line = data.count(b"\n", 0, exc.start) + 1
            doc.frontmatter_issues.insert(
                0,
                FrontmatterIssue(
                    message="file is not valid UTF-8", line=line, column=1, fatal=True
                ),
            )
            return doc

    def read_for_update(self, doc_path: str) -> KnowledgeDoc:
        """Read a note that is about to be saved, refusing if saving would lose metadata."""
        doc = self.read(doc_path)
        if doc.fatal_issue is not None:
            raise FrontmatterError(doc.path, doc.fatal_issue)
        return doc

    def iter_doc_paths(self, directory: str = "") -> list[str]:
        if not self.root.is_dir():
            return []
        norm_dir = normalize_dir_path(directory)
        base = (self.root / norm_dir) if norm_dir else self.root
        if not base.is_dir():
            return []

        paths: list[str] = []
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fname in sorted(filenames):
                if fname.startswith(".") or not fname.endswith(".md"):
                    continue
                full = Path(dirpath) / fname
                rel = full.relative_to(self.root).as_posix()
                paths.append(rel)
        return sorted(paths)

    def list_docs(self, directory: str = "") -> list[KnowledgeDoc]:
        docs: list[KnowledgeDoc] = []
        for p in self.iter_doc_paths(directory):
            try:
                docs.append(self.read(p))
            except DocNotFoundError:
                continue
        return docs

    def ls(self, directory: str = "", recursive: bool = False) -> dict:
        """List subdirectories and knowledge documents inside a directory."""
        norm_dir = normalize_dir_path(directory)
        base = (self.root / norm_dir) if norm_dir else self.root
        if not base.is_dir():
            return {"directory": norm_dir, "directories": [], "docs": []}

        if recursive:
            docs = self.list_docs(norm_dir)
            dirs_set: set[str] = set()
            for dirpath, dirnames, _ in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
                for d in dirnames:
                    rel = (Path(dirpath) / d).relative_to(self.root).as_posix()
                    dirs_set.add(rel)
            return {
                "directory": norm_dir,
                "directories": sorted(dirs_set),
                "docs": [self._doc_listing_item(d) for d in docs],
            }

        subdirs: list[dict] = []
        docs_here: list[dict] = []
        for entry in sorted(base.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.startswith("."):
                continue
            rel = entry.relative_to(self.root).as_posix()
            if entry.is_dir():
                count = len(self.iter_doc_paths(rel))
                subdirs.append({"name": entry.name, "path": rel, "doc_count": count})
            elif entry.is_file() and entry.name.endswith(".md"):
                doc = self.read(rel)
                docs_here.append(self._doc_listing_item(doc))
        return {
            "directory": norm_dir,
            "directories": subdirs,
            "docs": docs_here,
        }

    def _doc_listing_item(self, doc: KnowledgeDoc) -> dict:
        return {
            "path": doc.path,
            "title": doc.title,
            "summary": doc.summary,
            "scope": doc.scope,
            "pinned": doc.pinned,
            "tags": doc.tags,
            "votes": doc.votes.model_dump(),
            "needs_review": doc.votes.needs_review,
            "disputed": doc.votes.disputed,
            "origin_repo": doc.origin.repo if doc.origin else None,
        }

    def tree(self, directory: str = "", max_depth: int | None = None) -> TreeNode:
        """Build a recursive directory + document tree."""
        norm_dir = normalize_dir_path(directory)
        root_name = norm_dir.rsplit("/", 1)[-1] if norm_dir else "kb"
        root_node = TreeNode(name=root_name, path=norm_dir, kind="directory")

        base = (self.root / norm_dir) if norm_dir else self.root
        if not base.is_dir():
            return root_node

        def _populate(node: TreeNode, current_fs: Path, depth: int) -> int:
            if max_depth is not None and depth >= max_depth:
                rel = "" if current_fs == self.root else current_fs.relative_to(self.root).as_posix()
                node.doc_count = len(self.iter_doc_paths(rel))
                return node.doc_count

            total_docs = 0
            entries = sorted(
                (e for e in current_fs.iterdir() if not e.name.startswith(".")),
                key=lambda p: (not p.is_dir(), p.name.lower()),
            )
            for entry in entries:
                rel = entry.relative_to(self.root).as_posix()
                if entry.is_dir():
                    child_dir = TreeNode(name=entry.name, path=rel, kind="directory")
                    sub_count = _populate(child_dir, entry, depth + 1)
                    child_dir.doc_count = sub_count
                    node.children.append(child_dir)
                    total_docs += sub_count
                elif entry.is_file() and entry.name.endswith(".md"):
                    doc = self.read(rel)
                    node.children.append(
                        TreeNode(
                            name=entry.name,
                            path=doc.path,
                            kind="doc",
                            doc_count=1,
                            title=doc.title,
                            scope=doc.scope,
                            votes=doc.votes,
                            needs_review=doc.votes.needs_review,
                        )
                    )
                    total_docs += 1
            node.doc_count = total_docs
            return total_docs

        _populate(root_node, base, 0)
        return root_node

    def adjacent(self, doc_path: str) -> AdjacentResult:
        """Return hierarchically adjacent notes: same dir, parent dir, and immediate child dirs."""
        doc = self.read(doc_path)
        cur_dir = doc.directory
        base = (self.root / cur_dir) if cur_dir else self.root

        same_dir: list[AdjacentEntry] = []
        child_dirs: list[AdjacentEntry] = []
        parent_dir: list[AdjacentEntry] = []

        if base.is_dir():
            for entry in sorted(base.iterdir(), key=lambda p: p.name.lower()):
                if entry.name.startswith("."):
                    continue
                rel = entry.relative_to(self.root).as_posix()
                if entry.is_file() and entry.name.endswith(".md") and rel != doc.path:
                    sibling = self.read(rel)
                    same_dir.append(self._to_adjacent_entry(sibling))
                elif entry.is_dir():
                    for sub_entry in sorted(entry.iterdir(), key=lambda p: p.name.lower()):
                        if (
                            not sub_entry.name.startswith(".")
                            and sub_entry.is_file()
                            and sub_entry.name.endswith(".md")
                        ):
                            sub_rel = sub_entry.relative_to(self.root).as_posix()
                            child_dirs.append(self._to_adjacent_entry(self.read(sub_rel)))

        if cur_dir:
            parent_rel = posixpath.dirname(cur_dir)
            parent_fs = (self.root / parent_rel) if parent_rel else self.root
            if parent_fs.is_dir():
                for entry in sorted(parent_fs.iterdir(), key=lambda p: p.name.lower()):
                    if (
                        not entry.name.startswith(".")
                        and entry.is_file()
                        and entry.name.endswith(".md")
                    ):
                        p_rel = entry.relative_to(self.root).as_posix()
                        parent_dir.append(self._to_adjacent_entry(self.read(p_rel)))

        return AdjacentResult(
            path=doc.path,
            directory=cur_dir,
            same_dir=same_dir,
            parent_dir=parent_dir,
            child_dirs=child_dirs,
        )

    def _to_adjacent_entry(self, doc: KnowledgeDoc) -> AdjacentEntry:
        return AdjacentEntry(
            path=doc.path,
            title=doc.title,
            summary=doc.summary,
            scope=doc.scope,
            votes=doc.votes,
        )

    def create(
        self,
        doc_path: str,
        *,
        title: str,
        body: str,
        summary: str = "",
        scope: Scope = "global",
        pinned: bool = False,
        tags: list[str] | None = None,
        origin: Origin | None = None,
        applies_to: list[str] | None = None,
        relations: list[Relation] | None = None,
        overwrite: bool = False,
    ) -> KnowledgeDoc:
        """Create a new knowledge document, creating parent directories organically."""
        self.ensure_root()
        norm = normalize_doc_path(doc_path)
        fs_path = self.resolve_fs_path(norm)

        with vault_file_lock(self.config.lock_path):
            if fs_path.exists() and not overwrite:
                raise DocExistsError(f"Knowledge document already exists: {norm}")

            now = utc_now_iso()
            existing_votes = Votes()
            existing_extra: dict = {}
            created_at = now
            if fs_path.exists() and overwrite:
                old = self.read_for_update(norm)
                existing_votes = old.votes
                existing_extra = old.extra_frontmatter
                created_at = old.created_at or now

            doc = KnowledgeDoc(
                path=norm,
                title=title.strip(),
                summary=summary.strip(),
                scope=scope,
                pinned=pinned,
                tags=list(dict.fromkeys(t.strip() for t in (tags or []) if t.strip())),
                origin=origin,
                applies_to=list(dict.fromkeys(a.strip() for a in (applies_to or []) if a.strip())),
                relations=relations or [],
                votes=existing_votes,
                created_at=created_at,
                updated_at=now,
                verified_at=now,
                extra_frontmatter=existing_extra,
                body=body,
            )
            atomic_write_text(fs_path, serialize_markdown(doc))
            self.git.maybe_auto_commit(f"kovara: add {norm}", [norm])
            return self.read(norm)

    def write_raw(
        self,
        doc_path: str,
        raw_markdown: str,
        *,
        must_exist: bool = True,
    ) -> KnowledgeDoc:
        """Write raw Markdown directly (used by Web UI inline editor) and bump updated_at."""
        self.ensure_root()
        norm = normalize_doc_path(doc_path)
        fs_path = self.resolve_fs_path(norm)
        with vault_file_lock(self.config.lock_path):
            if must_exist and not fs_path.is_file():
                raise DocNotFoundError(f"Knowledge document not found: {norm}")
            parsed = parse_markdown(norm, raw_markdown, strict=True)
            now = utc_now_iso()
            if not parsed.created_at:
                parsed.created_at = now
            parsed.updated_at = now
            parsed.verified_at = now
            atomic_write_text(fs_path, serialize_markdown(parsed))
            self.git.maybe_auto_commit(f"kovara: edit {norm}", [norm])
            return self.read(norm)

    def save_doc(
        self,
        doc: KnowledgeDoc,
        *,
        touch_updated: bool = True,
        touch_verified: bool = False,
        commit_message: str | None = None,
        is_vote: bool = False,
    ) -> KnowledgeDoc:
        """Persist an updated KnowledgeDoc back to disk with decoupled timestamps."""
        self.ensure_root()
        norm = normalize_doc_path(doc.path)
        fs_path = self.resolve_fs_path(norm)
        now = utc_now_iso()
        doc.path = norm
        if not doc.created_at:
            doc.created_at = now
        if touch_updated:
            doc.updated_at = now
        if touch_verified:
            doc.verified_at = now
        with vault_file_lock(self.config.lock_path):
            atomic_write_text(fs_path, serialize_markdown(doc))
            self.git.maybe_auto_commit(
                commit_message or f"kovara: update {norm}",
                [norm],
                is_vote=is_vote,
            )
            return self.read(norm)

    def mutate(
        self,
        doc_path: str,
        change: Callable[[KnowledgeDoc], None],
        *,
        touch_updated: bool = True,
        touch_verified: bool = False,
        commit_message: str | None = None,
        is_vote: bool = False,
    ) -> KnowledgeDoc:
        """Read, change, and save a note under one lock so concurrent agents never lose edits."""
        with vault_file_lock(self.config.lock_path):
            doc = self.read_for_update(doc_path)
            change(doc)
            return self.save_doc(
                doc,
                touch_updated=touch_updated,
                touch_verified=touch_verified,
                commit_message=commit_message,
                is_vote=is_vote,
            )

    def update(
        self,
        doc_path: str,
        *,
        title: str | None = None,
        summary: str | None = None,
        body: str | None = None,
        append: str | None = None,
        scope: Scope | None = None,
        pinned: bool | None = None,
        tags: list[str] | None = None,
        applies_to: list[str] | None = None,
        origin: Origin | None = None,
        relations: list[Relation] | None = None,
    ) -> KnowledgeDoc:
        if body is not None and append is not None:
            raise ValueError("Pass either a replacement body or text to append, not both.")

        def _apply(doc: KnowledgeDoc) -> None:
            if title is not None:
                doc.title = title.strip()
            if summary is not None:
                doc.summary = summary.strip()
            if body is not None:
                doc.body = body
            if append is not None:
                base = doc.body.rstrip("\n")
                doc.body = f"{base}\n\n{append}\n" if base else f"{append}\n"
            if scope is not None:
                doc.scope = scope
                doc.preserved_frontmatter.pop("scope", None)
            if pinned is not None:
                doc.pinned = pinned
                doc.preserved_frontmatter.pop("pinned", None)
            if tags is not None:
                doc.tags = list(dict.fromkeys(t.strip() for t in tags if t.strip()))
            if applies_to is not None:
                doc.applies_to = list(dict.fromkeys(a.strip() for a in applies_to if a.strip()))
            if origin is not None:
                doc.origin = origin
            if relations is not None:
                doc.relations = relations

        return self.mutate(doc_path, _apply, touch_updated=True, touch_verified=True)

    def add_relation(
        self,
        src_path: str,
        target_path: str,
        rel_type: RelationType = "related",
        note: str | None = None,
    ) -> KnowledgeDoc:
        norm_src = normalize_doc_path(src_path)
        norm_target = normalize_doc_path(target_path)
        if norm_target == norm_src:
            raise ValueError("Cannot link a document to itself.")

        def _link(doc: KnowledgeDoc) -> None:
            for rel in doc.relations:
                if rel.target == norm_target and rel.type == rel_type:
                    rel.note = note or rel.note
                    return
            doc.relations.append(
                Relation(target=norm_target, type=rel_type, note=note, source="frontmatter")
            )

        return self.mutate(
            norm_src,
            _link,
            commit_message=f"kovara: link {norm_src} -> {norm_target} ({rel_type})",
        )

    def remove_relation(
        self,
        src_path: str,
        target_path: str,
        rel_type: str | None = None,
    ) -> KnowledgeDoc:
        norm_src = normalize_doc_path(src_path)
        norm_target = normalize_doc_path(target_path)

        def _unlink(doc: KnowledgeDoc) -> None:
            doc.relations = [
                rel
                for rel in doc.relations
                if not (rel.target == norm_target and rel_type in (None, rel.type))
            ]

        return self.mutate(
            norm_src,
            _unlink,
            commit_message=f"kovara: unlink {norm_src} -> {norm_target}",
        )

    def delete(self, doc_path: str) -> str:
        norm = normalize_doc_path(doc_path)
        fs_path = self.resolve_fs_path(norm)
        with vault_file_lock(self.config.lock_path):
            if not fs_path.is_file():
                raise DocNotFoundError(f"Knowledge document not found: {norm}")
            fs_path.unlink()
            self._prune_empty_parents(fs_path.parent)
            self.git.maybe_auto_commit(f"kovara: rm {norm}", [norm])
            return norm

    def move(self, src_path: str, dst_path: str) -> tuple[KnowledgeDoc, list[str]]:
        """Move a note and return it with the backlink files that were rewritten."""
        report = self.move_with_report(src_path, dst_path)
        return report.doc, report.rewritten_backlinks

    def move_with_report(self, src_path: str, dst_path: str) -> MoveReport:
        """Move a note, rewriting its links, every backlink, and its vote history in one lock.

        The source file is removed last, so a crash midway leaves a duplicate, never a loss.
        """
        src_norm = normalize_doc_path(src_path)
        dst_norm = normalize_doc_path(dst_path)
        if src_norm == dst_norm:
            return MoveReport(self.read(src_norm), [])

        src_fs = self.resolve_fs_path(src_norm)
        dst_fs = self.resolve_fs_path(dst_norm)

        with vault_file_lock(self.config.lock_path):
            if not src_fs.is_file():
                raise DocNotFoundError(f"Knowledge document not found: {src_norm}")
            if dst_fs.exists():
                raise DocExistsError(f"Destination already exists: {dst_norm}")

            doc = self.read(src_norm)
            head = _verbatim_head(doc)
            # Rewrite relative ./ and ../ links inside the moved file itself
            new_own_body, _ = rewrite_outgoing_relative_links(doc.body, src_norm, dst_norm)
            doc.body = new_own_body
            doc.path = dst_norm
            doc.updated_at = utc_now_iso()

            dst_fs.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(
                dst_fs, serialize_markdown(doc) if head is None else head + doc.body
            )

            # Rewrite incoming references across all other documents
            rewritten: list[str] = []
            for other_path in self.iter_doc_paths():
                if other_path in (src_norm, dst_norm):
                    continue
                other = self.read(other_path)
                try:
                    head = _verbatim_head(other)
                except FrontmatterError:
                    continue  # not UTF-8: lint reports it, rewriting would corrupt it
                changed = False
                new_rels: list[Relation] = []
                for rel in other.relations:
                    if rel.target == src_norm:
                        new_rels.append(
                            Relation(
                                target=dst_norm,
                                type=rel.type,
                                note=rel.note,
                                source=rel.source,
                            )
                        )
                        changed = True
                    else:
                        new_rels.append(rel)
                new_body, body_changed = rewrite_links_in_body(
                    other.body, src_norm, dst_norm, other.path
                )
                if changed or body_changed:
                    other.relations = new_rels
                    other.body = new_body
                    other.updated_at = utc_now_iso()
                    atomic_write_text(
                        self.resolve_fs_path(other.path),
                        serialize_markdown(other) if head is None else head + new_body,
                    )
                    rewritten.append(other.path)

            migrated = migrate_ledger_path(self.config.votes_log_path, src_norm, dst_norm)
            src_fs.unlink()
            self._prune_empty_parents(src_fs.parent)

            self.git.maybe_auto_commit(
                f"kovara: mv {src_norm} -> {dst_norm}",
                [src_norm, dst_norm, *rewritten],
            )
            return MoveReport(self.read(dst_norm), rewritten, migrated)

    def prune_empty_dirs(self) -> list[str]:
        """Remove all empty non-hidden directories inside the vault."""
        if not self.root.is_dir():
            return []
        removed: list[str] = []
        with vault_file_lock(self.config.lock_path):
            for dirpath, dirnames, filenames in os.walk(self.root, topdown=False):
                cur = Path(dirpath)
                if cur == self.root:
                    continue
                rel = cur.relative_to(self.root).as_posix()
                if any(part.startswith(".") for part in rel.split("/")):
                    continue
                visible_files = [f for f in filenames if not f.startswith(".")]
                visible_dirs = [
                    d for d in dirnames if not d.startswith(".") and (cur / d).exists()
                ]
                if not visible_files and not visible_dirs:
                    try:
                        cur.rmdir()
                        removed.append(rel)
                    except OSError:
                        pass
        return sorted(removed)

    def _prune_empty_parents(self, directory: Path) -> None:
        root_resolved = self.root.resolve()
        cur = directory.resolve()
        while cur != root_resolved and root_resolved in cur.parents:
            try:
                cur.rmdir()
            except OSError:
                break
            cur = cur.parent
