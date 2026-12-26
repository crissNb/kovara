"""Hierarchical Markdown vault operations.

Directories are never hardcoded: the vault starts empty and parent folders are
created organically when knowledge notes are added.
"""

from __future__ import annotations

import os
import posixpath
from pathlib import Path

from kovara.config import KovaraConfig
from kovara.markdown import (
    atomic_write_text,
    normalize_dir_path,
    normalize_doc_path,
    parse_markdown,
    rewrite_links_in_body,
    serialize_markdown,
    utc_now_iso,
)
from kovara.models import (
    AdjacentEntry,
    AdjacentResult,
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


class Vault:
    """Manages plain-text Markdown knowledge documents on disk."""

    def __init__(self, config: KovaraConfig) -> None:
        self.config = config
        self.root = config.vault_dir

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

    def read(self, doc_path: str) -> KnowledgeDoc:
        norm = normalize_doc_path(doc_path)
        fs_path = self.resolve_fs_path(norm)
        if not fs_path.is_file():
            raise DocNotFoundError(f"Knowledge document not found: {norm}")
        raw = fs_path.read_text(encoding="utf-8")
        return parse_markdown(norm, raw)

    def iter_doc_paths(self, directory: str = "") -> list[str]:
        if not self.root.is_dir():
            return []
        norm_dir = normalize_dir_path(directory)
        base = (self.root / norm_dir) if norm_dir else self.root
        if not base.is_dir():
            return []

        paths: list[str] = []
        for dirpath, dirnames, filenames in os.walk(base):
            # Skip hidden directories (.git, .obsidian, etc.)
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fname in sorted(filenames):
                if fname.startswith(".") or not fname.endswith(".md"):
                    continue
                full = Path(dirpath) / fname
                rel = full.relative_to(self.root).as_posix()
                paths.append(rel)
        return sorted(paths)

    def list_docs(self, directory: str = "") -> list[KnowledgeDoc]:
        return [self.read(p) for p in self.iter_doc_paths(directory)]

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
            "tags": doc.tags,
            "votes": doc.votes.model_dump(),
            "needs_review": doc.votes.needs_review,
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
                    # Direct docs inside immediate child directories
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
        if fs_path.exists() and not overwrite:
            raise DocExistsError(f"Knowledge document already exists: {norm}")

        now = utc_now_iso()
        existing_votes = Votes()
        created_at = now
        if fs_path.exists() and overwrite:
            old = self.read(norm)
            existing_votes = old.votes
            created_at = old.created_at or now

        doc = KnowledgeDoc(
            path=norm,
            title=title.strip(),
            summary=summary.strip(),
            scope=scope,
            tags=list(dict.fromkeys(t.strip() for t in (tags or []) if t.strip())),
            origin=origin,
            applies_to=list(dict.fromkeys(a.strip() for a in (applies_to or []) if a.strip())),
            relations=relations or [],
            votes=existing_votes,
            created_at=created_at,
            updated_at=now,
            body=body,
        )
        raw = serialize_markdown(doc)
        atomic_write_text(fs_path, raw)
        return self.read(norm)

    def write_raw(self, doc_path: str, raw_markdown: str) -> KnowledgeDoc:
        """Write raw Markdown directly (used by Web UI inline editor) and normalize updated_at."""
        self.ensure_root()
        norm = normalize_doc_path(doc_path)
        fs_path = self.resolve_fs_path(norm)
        parsed = parse_markdown(norm, raw_markdown)
        now = utc_now_iso()
        if not parsed.created_at:
            parsed.created_at = now
        parsed.updated_at = now
        # If raw already had frontmatter, preserve user's formatting closely while updating timestamp
        if raw_markdown.lstrip().startswith("---"):
            atomic_write_text(fs_path, raw_markdown if raw_markdown.endswith("\n") else raw_markdown + "\n")
        else:
            atomic_write_text(fs_path, serialize_markdown(parsed))
        return self.read(norm)

    def save_doc(self, doc: KnowledgeDoc) -> KnowledgeDoc:
        """Persist an updated KnowledgeDoc back to disk."""
        self.ensure_root()
        norm = normalize_doc_path(doc.path)
        fs_path = self.resolve_fs_path(norm)
        doc.path = norm
        doc.updated_at = utc_now_iso()
        if not doc.created_at:
            doc.created_at = doc.updated_at
        atomic_write_text(fs_path, serialize_markdown(doc))
        return self.read(norm)

    def update(
        self,
        doc_path: str,
        *,
        title: str | None = None,
        summary: str | None = None,
        body: str | None = None,
        scope: Scope | None = None,
        tags: list[str] | None = None,
        applies_to: list[str] | None = None,
        origin: Origin | None = None,
        relations: list[Relation] | None = None,
    ) -> KnowledgeDoc:
        doc = self.read(doc_path)
        if title is not None:
            doc.title = title.strip()
        if summary is not None:
            doc.summary = summary.strip()
        if body is not None:
            doc.body = body
        if scope is not None:
            doc.scope = scope
        if tags is not None:
            doc.tags = list(dict.fromkeys(t.strip() for t in tags if t.strip()))
        if applies_to is not None:
            doc.applies_to = list(dict.fromkeys(a.strip() for a in applies_to if a.strip()))
        if origin is not None:
            doc.origin = origin
        if relations is not None:
            doc.relations = relations
        return self.save_doc(doc)

    def add_relation(
        self,
        src_path: str,
        target_path: str,
        rel_type: RelationType = "related",
        note: str | None = None,
    ) -> KnowledgeDoc:
        doc = self.read(src_path)
        norm_target = normalize_doc_path(target_path)
        if norm_target == doc.path:
            raise ValueError("Cannot link a document to itself.")

        updated_rels: list[Relation] = []
        replaced = False
        for rel in doc.relations:
            if rel.target == norm_target and rel.type == rel_type:
                updated_rels.append(
                    Relation(target=norm_target, type=rel_type, note=note or rel.note, source="frontmatter")
                )
                replaced = True
            else:
                updated_rels.append(rel)
        if not replaced:
            updated_rels.append(
                Relation(target=norm_target, type=rel_type, note=note, source="frontmatter")
            )
        doc.relations = updated_rels
        return self.save_doc(doc)

    def remove_relation(self, src_path: str, target_path: str, rel_type: str | None = None) -> KnowledgeDoc:
        doc = self.read(src_path)
        norm_target = normalize_doc_path(target_path)
        doc.relations = [
            rel
            for rel in doc.relations
            if not (rel.target == norm_target and (rel_type is None or rel.type == rel_type))
        ]
        return self.save_doc(doc)

    def delete(self, doc_path: str) -> str:
        norm = normalize_doc_path(doc_path)
        fs_path = self.resolve_fs_path(norm)
        if not fs_path.is_file():
            raise DocNotFoundError(f"Knowledge document not found: {norm}")
        fs_path.unlink()
        self._prune_empty_parents(fs_path.parent)
        return norm

    def move(self, src_path: str, dst_path: str) -> tuple[KnowledgeDoc, list[str]]:
        """Move/rename a document and rewrite all incoming links across the vault."""
        src_norm = normalize_doc_path(src_path)
        dst_norm = normalize_doc_path(dst_path)
        if src_norm == dst_norm:
            return self.read(src_norm), []

        src_fs = self.resolve_fs_path(src_norm)
        dst_fs = self.resolve_fs_path(dst_norm)
        if not src_fs.is_file():
            raise DocNotFoundError(f"Knowledge document not found: {src_norm}")
        if dst_fs.exists():
            raise DocExistsError(f"Destination already exists: {dst_norm}")

        doc = self.read(src_norm)
        dst_fs.parent.mkdir(parents=True, exist_ok=True)
        doc.path = dst_norm
        doc.updated_at = utc_now_iso()
        atomic_write_text(dst_fs, serialize_markdown(doc))
        src_fs.unlink()
        self._prune_empty_parents(src_fs.parent)

        # Rewrite incoming references across all other documents
        rewritten: list[str] = []
        for other_path in self.iter_doc_paths():
            if other_path == dst_norm:
                continue
            other = self.read(other_path)
            changed = False
            new_rels: list[Relation] = []
            for rel in other.relations:
                if rel.target == src_norm:
                    new_rels.append(
                        Relation(target=dst_norm, type=rel.type, note=rel.note, source=rel.source)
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
                self.save_doc(other)
                rewritten.append(other.path)

        return self.read(dst_norm), rewritten

    def _prune_empty_parents(self, directory: Path) -> None:
        root_resolved = self.root.resolve()
        cur = directory.resolve()
        while cur != root_resolved and root_resolved in cur.parents:
            try:
                cur.rmdir()
            except OSError:
                break
            cur = cur.parent
