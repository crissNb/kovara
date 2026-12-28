"""Hierarchical Markdown vault operations.

Directories are never hardcoded: the vault starts empty and parent folders are
created organically when knowledge notes are added.
"""

from __future__ import annotations

import contextlib
import difflib
import os
import posixpath
import secrets
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from kovara.agents import known_name
from kovara.code_refs import renew_code_refs
from kovara.config import KovaraConfig
from kovara.editing import edit_body
from kovara.git_vault import VaultGit
from kovara.ledger import migrate_ledger_path, read_ledger
from kovara.links import NoteNames, note_name
from kovara.locking import vault_file_lock
from kovara.markdown import (
    FrontmatterError,
    _normalize_timestamp,
    atomic_write_text,
    body_hash,
    edit_hash,
    normalize_dir_path,
    normalize_doc_path,
    parse_markdown,
    rewrite_links_in_body,
    rewrite_outgoing_relative_links,
    serialize_markdown,
    time_of,
    utc_now_iso,
)
from kovara.models import (
    BUILTIN_KINDS,
    AdjacentEntry,
    AdjacentResult,
    CodeRef,
    FrontmatterIssue,
    KnowledgeDoc,
    NoteStatus,
    Origin,
    Relation,
    RelationType,
    Scope,
    TreeNode,
    Votes,
    WorkspaceIdentity,
)
from kovara.secret_guard import reject_new_secrets
from kovara.usage import UsageLog
from kovara.vote_state import VoteLedger, judge

# Written by Finder and Explorer into any folder a person opens
_FOLDER_JUNK = {".DS_Store", "Thumbs.db", "desktop.ini"}


def _parse_day(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > 10 and ("T" in text or " " in text):
        try:
            return _normalize_timestamp(datetime.fromisoformat(text))
        except ValueError:
            pass
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError as exc:
        raise ValueError(f"Not a date (use YYYY-MM-DD): {value!r}") from exc


def _parse_occurred_at(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > 10 and ("T" in text or " " in text):
        try:
            return _normalize_timestamp(datetime.fromisoformat(text))
        except ValueError as exc:
            raise ValueError(f"Not a valid ISO timestamp: {value!r}") from exc
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError as exc:
        raise ValueError(f"Not a valid ISO date or timestamp: {value!r}") from exc


class DocNotFoundError(FileNotFoundError):
    """Raised when a requested knowledge document does not exist."""

    def __init__(self, message: str, candidates: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.candidates = list(candidates)


class AmbiguousNoteError(DocNotFoundError):
    """Raised when a file name without its folder fits several notes."""


class EditConflictError(ValueError):
    """Raised when a note says something else than when the caller read it."""


class DocExistsError(FileExistsError):
    """Raised when creating a document that already exists without overwrite."""


@dataclass(slots=True)
class MoveReport:
    """Everything a move touched besides the note itself."""

    doc: KnowledgeDoc
    rewritten_backlinks: list[str]
    migrated_votes: int = 0


def _take_over_metadata(dst: KnowledgeDoc, src: KnowledgeDoc) -> None:
    """Keep what finds, dates and rates ``src`` when its text moves to ``dst``."""
    dst.tags = list(dict.fromkeys([*dst.tags, *src.tags]))
    names = [name for name in (src.title, *src.aliases) if name != dst.title]
    dst.aliases = list(dict.fromkeys([*dst.aliases, *names]))
    if dst.scope == src.scope == "project":
        dst.applies_to = list(dict.fromkeys([*dst.applies_to, *src.applies_to]))
    known = {ref.path for ref in dst.code_refs}
    if (dst.origin and dst.origin.repo) == (src.origin and src.origin.repo):
        dst.code_refs += [ref for ref in src.code_refs if ref.path not in known]
    relations: list[Relation] = []
    for rel in (*dst.relations, *src.relations):
        if rel.target not in (dst.path, src.path) and all(
            (rel.type, rel.target) != (r.type, r.target) for r in relations
        ):
            relations.append(rel)
    dst.relations = relations
    dst.votes.up += src.votes.up
    dst.votes.down += src.votes.down
    dst.votes.resolved += src.votes.resolved
    dst.pinned = dst.pinned or src.pinned
    if src.created_at and dst.created_at:
        dst.created_at = min(src.created_at, dst.created_at)


def _names(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(filter(None, (v.strip() for v in values))))


def new_note_id() -> str:
    """A ULID: unique, and sorted by creation time (https://github.com/ulid/spec)."""
    number = (time.time_ns() // 1_000_000) << 80 | secrets.randbits(80)
    digits = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    return "".join(digits[number >> shift & 31] for shift in range(125, -1, -5))


def _verbatim_head(doc: KnowledgeDoc) -> str | None:
    """Raw frontmatter of a note that cannot be re-serialized, or None for a healthy note."""
    issue = doc.fatal_issue
    if issue is None:
        return None
    if "UTF-8" in issue.message:
        raise FrontmatterError(doc.path, issue)
    return doc.raw.removesuffix(doc.body) if doc.body else doc.raw


def _is_case_variant(first: Path, second: Path) -> bool:
    """Whether two spellings name one file because the disk ignores case (macOS, Windows)."""
    return (
        str(first) != str(second)
        and str(first).lower() == str(second).lower()
        and second.exists()
        and first.samefile(second)
    )


def _remove_empty_dir(folder: Path) -> bool:
    """Remove a folder without real content; False if something is in it."""
    try:
        names = {entry.name for entry in folder.iterdir()}
        if not names <= _FOLDER_JUNK:
            return False
        for name in names:
            (folder / name).unlink()
        folder.rmdir()
    except OSError:
        return False
    return True


class Vault:
    """Manages plain-text Markdown knowledge documents on disk."""

    def __init__(
        self,
        config: KovaraConfig,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config
        self.root = config.vault_dir
        self.git = VaultGit(config)
        self._now_fn = now

    def _clock_now(self) -> datetime | None:
        if self._now_fn is None:
            return None
        dt = self._now_fn()
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)

    def _now_iso(self) -> str:
        if self._now_fn is None:
            return utc_now_iso()
        return _normalize_timestamp(self._now_fn()) or utc_now_iso()

    def _allowed_kinds(self) -> tuple[str, ...]:
        return (*BUILTIN_KINDS, *self.config.custom_kinds)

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

        wanted_stem = note_name(norm)
        stem_matches = NoteNames(all_paths).matches(norm)
        if len(stem_matches) == 1:
            return stem_matches[0], []
        if len(stem_matches) > 1:
            return None, stem_matches[:5]

        # Fuzzy close matches on full path and stem
        norm_key = norm.removesuffix(".md").lower()
        scored: list[tuple[float, str]] = []
        for p in all_paths:
            p_no_ext = p.removesuffix(".md").lower()
            stem_key = note_name(p)
            r1 = difflib.SequenceMatcher(None, norm_key, p_no_ext).ratio()
            r2 = difflib.SequenceMatcher(None, wanted_stem, stem_key).ratio()
            best = max(r1, r2)
            if wanted_stem in p_no_ext:
                best = max(best, 0.78)
            if best >= 0.58:
                scored.append((best, p))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return None, [p for _, p in scored[:5]]

    def find(self, ref: str, *, to_change: bool = False) -> str:
        """Path of the note meant by ``ref``: its path or just its file name.

        With ``to_change`` a wrong folder is an error instead of being ignored, so an edit or
        deletion never lands on another note that happens to have the same file name.
        """
        path, candidates = self.resolve_ref(ref)
        other_folder = "/" in ref and path and path.lower() != normalize_doc_path(ref).lower()
        if path and other_folder and to_change:
            path, candidates = None, [path]
        if path is not None:
            return path
        names = NoteNames(candidates).matches(ref) if "/" not in ref else []
        if len(names) > 1:
            raise AmbiguousNoteError(f"Several notes are called {ref!r}; use the path.", names)
        raise DocNotFoundError(f"Knowledge document not found: {ref}", candidates)

    def read(self, doc_path: str) -> KnowledgeDoc:
        norm = normalize_doc_path(doc_path)
        fs_path = self.resolve_fs_path(norm)
        if not fs_path.is_file():
            raise DocNotFoundError(f"Knowledge document not found: {norm}")
        modified_at = time_of(fs_path.stat().st_mtime_ns)
        data = fs_path.read_bytes()
        try:
            doc = parse_markdown(
                norm,
                data.decode("utf-8").replace("\r\n", "\n"),
                allowed_kinds=self._allowed_kinds(),
            )
        except UnicodeDecodeError as exc:
            doc = parse_markdown(
                norm,
                data.decode("utf-8", errors="replace"),
                allowed_kinds=self._allowed_kinds(),
            )
            line = data.count(b"\n", 0, exc.start) + 1
            doc.frontmatter_issues.insert(
                0,
                FrontmatterIssue(
                    message="file is not valid UTF-8", line=line, column=1, fatal=True
                ),
            )
        doc.modified_at = modified_at
        return doc

    def read_for_update(self, doc_path: str) -> KnowledgeDoc:
        """Read a note that is about to be saved, refusing if saving would lose metadata."""
        doc = self.read(doc_path)
        if doc.fatal_issue is not None:
            raise FrontmatterError(doc.path, doc.fatal_issue)
        return doc

    def _entries(self, directory: Path) -> list[os.DirEntry[str]]:
        """Visible entries by name, without symlinks that lead outside the vault.

        Directory symlinks are never followed: they can form cycles, and a note must have
        exactly one path.
        """
        entries: list[os.DirEntry[str]] = []
        with os.scandir(directory) as it:
            for entry in it:
                if entry.name.startswith("."):
                    continue
                if entry.is_symlink() and (entry.is_dir() or not self._is_inside(entry.path)):
                    continue
                entries.append(entry)
        return sorted(entries, key=lambda e: e.name.lower())

    def _is_inside(self, fs_path: str) -> bool:
        return self.root.resolve() in Path(fs_path).resolve().parents

    def _rel(self, entry: os.DirEntry[str]) -> str:
        return Path(entry.path).relative_to(self.root).as_posix()

    def scan(self, directory: str = "") -> dict[str, tuple[int, int]]:
        """Map every note path to ``(mtime_ns, size)`` in a single directory walk."""
        norm_dir = normalize_dir_path(directory)
        base = (self.root / norm_dir) if norm_dir else self.root
        if not base.is_dir():
            return {}
        # Runs before every search, hence plain strings instead of Path objects and `_entries`
        found: dict[str, tuple[int, int]] = {}
        pending = [f"{norm_dir}/" if norm_dir else ""]
        while pending:
            folder = pending.pop()
            try:
                with os.scandir(f"{self.root}/{folder}") as listing:
                    entries = list(listing)
            except FileNotFoundError:
                continue  # removed by another agent mid-walk
            for entry in entries:
                name = entry.name
                if name.startswith(".") or (
                    entry.is_symlink() and (entry.is_dir() or not self._is_inside(entry.path))
                ):
                    continue
                if entry.is_dir():
                    pending.append(f"{folder}{name}/")
                elif name.endswith(".md"):
                    with contextlib.suppress(FileNotFoundError):
                        st = entry.stat()
                        found[folder + name] = (st.st_mtime_ns, st.st_size)
        return dict(sorted(found.items()))

    def iter_doc_paths(self, directory: str = "") -> list[str]:
        return list(self.scan(directory))

    def external_symlinks(self) -> list[str]:
        """Symlinks Kovara skips because they leave the vault (or point at a directory)."""
        skipped: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in (*dirnames, *(f for f in filenames if f.endswith(".md"))):
                full = os.path.join(dirpath, name)
                if (
                    not name.startswith(".")
                    and os.path.islink(full)
                    and (os.path.isdir(full) or not self._is_inside(full))
                ):
                    skipped.append(Path(full).relative_to(self.root).as_posix())
        return sorted(skipped)

    def list_docs(self, directory: str = "") -> list[KnowledgeDoc]:
        docs: list[KnowledgeDoc] = []
        for p in self.iter_doc_paths(directory):
            try:
                docs.append(self.read(p))
            except DocNotFoundError:
                continue
        return docs

    def ls(
        self, directory: str = "", recursive: bool = False, notes: Iterable[KnowledgeDoc] = ()
    ) -> dict:
        """List subdirectories and knowledge documents inside a directory.

        ``notes`` are used as they are, for example from the index, which knows more about votes
        than the files and spares reading them; other notes are read from disk.
        """
        known = {doc.path: doc for doc in notes}
        norm_dir = normalize_dir_path(directory)
        base = (self.root / norm_dir) if norm_dir else self.root
        if not base.is_dir():
            return {"directory": norm_dir, "directories": [], "docs": []}

        if recursive:
            docs = [known.get(p) or self.read(p) for p in self.iter_doc_paths(norm_dir)]
            folders: list[str] = []
            for dirpath, dirnames, _ in os.walk(base):
                dirnames[:] = sorted(
                    d
                    for d in dirnames
                    if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d))
                )
                folders += [
                    (Path(dirpath) / d).relative_to(self.root).as_posix() for d in dirnames
                ]
            return {
                "directory": norm_dir,
                "directories": [
                    {
                        "name": posixpath.basename(folder),
                        "path": folder,
                        "doc_count": sum(d.path.startswith(f"{folder}/") for d in docs),
                    }
                    for folder in sorted(folders)
                ],
                "docs": [self._doc_listing_item(d) for d in docs],
            }

        subdirs: list[dict] = []
        docs_here: list[dict] = []
        for entry in self._entries(base):
            rel = self._rel(entry)
            if entry.is_dir():
                count = len(self.iter_doc_paths(rel))
                subdirs.append({"name": entry.name, "path": rel, "doc_count": count})
            elif entry.is_file() and entry.name.endswith(".md"):
                docs_here.append(self._doc_listing_item(known.get(rel) or self.read(rel)))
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

    def tree(
        self,
        directory: str = "",
        max_depth: int | None = None,
        notes: Iterable[KnowledgeDoc] = (),
    ) -> TreeNode:
        """Build a recursive directory + document tree; see ``ls`` for ``notes``."""
        known = {doc.path: doc for doc in notes}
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
            entries = sorted(self._entries(current_fs), key=lambda e: not e.is_dir())
            for entry in entries:
                rel = self._rel(entry)
                if entry.is_dir():
                    child_dir = TreeNode(name=entry.name, path=rel, kind="directory")
                    sub_count = _populate(child_dir, Path(entry.path), depth + 1)
                    child_dir.doc_count = sub_count
                    node.children.append(child_dir)
                    total_docs += sub_count
                elif entry.is_file() and entry.name.endswith(".md"):
                    doc = known.get(rel) or self.read(rel)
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

        child_dirs: list[AdjacentEntry] = []
        parent_dir: list[AdjacentEntry] = []

        def _notes_in(directory: Path) -> list[AdjacentEntry]:
            return [
                self._to_adjacent_entry(self.read(self._rel(entry)))
                for entry in self._entries(directory)
                if entry.is_file() and entry.name.endswith(".md") and self._rel(entry) != doc.path
            ]

        same_dir = _notes_in(base)
        for entry in self._entries(base):
            if entry.is_dir():
                child_dirs.extend(_notes_in(Path(entry.path)))
        if cur_dir:
            parent_dir = _notes_in(self.root / posixpath.dirname(cur_dir))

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
        status: NoteStatus = "active",
        valid_from: str | None = None,
        valid_until: str | None = None,
        kind: str | None = None,
        occurred_at: str | None = None,
        extra_frontmatter: dict[str, Any] | None = None,
        aliases: list[str] | None = None,
        code_refs: list[CodeRef] | None = None,
        by: str | None = None,
        overwrite: bool = False,
        allow_secrets: bool = False,
    ) -> KnowledgeDoc:
        """Create a new knowledge document, creating parent directories organically."""
        self.ensure_root()
        norm = normalize_doc_path(doc_path)
        fs_path = self.resolve_fs_path(norm)

        with vault_file_lock(self.config.lock_path):
            if fs_path.exists() and not overwrite:
                raise DocExistsError(f"Knowledge document already exists: {norm}")

            now = self._now_iso()
            existing_votes = Votes()
            existing_extra: dict[str, Any] = {}
            existing_raw = ""
            created_at = now
            note_id, author = new_note_id(), known_name(by)
            if fs_path.exists() and overwrite:
                old = self.read_for_update(norm)
                existing_votes = old.votes
                existing_extra = old.extra_frontmatter
                existing_raw = old.raw
                created_at = old.created_at or now
                note_id, author = old.id or note_id, old.author or author

            merged_extra = {**existing_extra, **(extra_frontmatter or {})}
            doc = KnowledgeDoc(
                path=norm,
                title=title.strip(),
                id=note_id,
                summary=summary.strip(),
                kind=kind,
                scope=scope,
                pinned=pinned,
                status=status,
                valid_from=_parse_day(valid_from),
                valid_until=_parse_day(valid_until),
                tags=list(dict.fromkeys(t.strip() for t in (tags or []) if t.strip())),
                aliases=_names(aliases or []),
                origin=self._shareable(origin),
                applies_to=list(dict.fromkeys(a.strip() for a in (applies_to or []) if a.strip())),
                code_refs=code_refs or [],
                relations=relations or [],
                votes=existing_votes,
                created_at=created_at,
                updated_at=now,
                verified_at=now,
                occurred_at=_parse_occurred_at(occurred_at),
                author=author,
                extra_frontmatter=merged_extra,
                body=body,
            )
            text = serialize_markdown(doc)
            if not allow_secrets:
                reject_new_secrets(text, existing_raw)
            atomic_write_text(fs_path, text)
            self.git.maybe_auto_commit(f"kovara: add {norm}", [norm])
            return self.read(norm)

    def write_raw(
        self,
        doc_path: str,
        raw_markdown: str,
        *,
        must_exist: bool = True,
        allow_secrets: bool = False,
        expected_hash: str | None = None,
    ) -> KnowledgeDoc:
        """Write raw Markdown directly (used by Web UI inline editor) and bump updated_at.

        ``expected_hash`` is the ``edit_hash`` of the text the caller started from.
        """
        self.ensure_root()
        norm = normalize_doc_path(doc_path)
        fs_path = self.resolve_fs_path(norm)
        with vault_file_lock(self.config.lock_path):
            if must_exist and not fs_path.is_file():
                raise DocNotFoundError(f"Knowledge document not found: {norm}")
            parsed = parse_markdown(
                norm,
                raw_markdown,
                strict=True,
                allowed_kinds=self._allowed_kinds(),
            )
            if expected_hash is not None and fs_path.is_file():
                current = self.read(norm)
                self._require_unchanged(current, expected_hash)
                parsed.votes = current.votes  # may have changed since, which is no conflict
            if not allow_secrets:
                reject_new_secrets(raw_markdown, self.read(norm).raw if fs_path.is_file() else "")
            now = self._now_iso()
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
        now = self._now_iso()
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

    @staticmethod
    def _require_unchanged(doc: KnowledgeDoc, expected_hash: str | None) -> None:
        if expected_hash is not None and expected_hash != edit_hash(doc.raw):
            raise EditConflictError(
                f"{doc.path} was changed since you read it. Nothing was saved: "
                "read it again, then redo your edit."
            )

    def mutate(
        self,
        doc_path: str,
        change: Callable[[KnowledgeDoc], None],
        *,
        touch_updated: bool = True,
        touch_verified: bool = False,
        commit_message: str | None = None,
        is_vote: bool = False,
        allow_secrets: bool = False,
        expected_hash: str | None = None,
    ) -> KnowledgeDoc:
        """Read, change, and save a note under one lock so concurrent agents never lose edits.

        ``expected_hash`` is the ``edit_hash`` of the text the caller based its change on.
        """
        with vault_file_lock(self.config.lock_path):
            doc = self.read_for_update(doc_path)
            self._require_unchanged(doc, expected_hash)
            change(doc)
            if not allow_secrets:
                reject_new_secrets(serialize_markdown(doc), doc.raw)
            return self.save_doc(
                doc,
                touch_updated=touch_updated,
                touch_verified=touch_verified,
                commit_message=commit_message,
                is_vote=is_vote,
            )

    def _shareable(self, origin: Origin | None) -> Origin | None:
        """Team notes are committed, so they must not name folders of the computer."""
        if origin is None or self.config.team_root is None:
            return origin
        return origin.model_copy(update={"path": None})

    def update(
        self,
        doc_path: str,
        *,
        title: str | None = None,
        summary: str | None = None,
        body: str | None = None,
        append: str | None = None,
        find: str | None = None,
        replace: str | None = None,
        section: str | None = None,
        scope: Scope | None = None,
        pinned: bool | None = None,
        tags: list[str] | None = None,
        add_tags: list[str] | None = None,
        remove_tags: list[str] | None = None,
        applies_to: list[str] | None = None,
        origin: Origin | None = None,
        relations: list[Relation] | None = None,
        status: NoteStatus | None = None,
        valid_from: str | None = None,
        valid_until: str | None = None,
        kind: str | None = None,
        occurred_at: str | None = None,
        extra_frontmatter: dict[str, Any] | None = None,
        aliases: list[str] | None = None,
        code_refs: list[CodeRef] | None = None,
        by: str | None = None,
        workspace: WorkspaceIdentity | None = None,
        allow_secrets: bool = False,
        expected_hash: str | None = None,
    ) -> KnowledgeDoc:
        """Change selected fields; an empty ``valid_from``, ``valid_until`` or ``kind`` removes it.

        ``body``, ``append`` and ``find``/``replace`` are alternatives; ``section`` limits them to
        one heading (see ``edit_body``).
        """
        edits_body = any(x is not None for x in (body, append, find, replace, section))

        def _apply(doc: KnowledgeDoc) -> None:
            if title is not None:
                doc.title = title.strip()
            if summary is not None:
                doc.summary = summary.strip()
            if edits_body:
                doc.body = edit_body(
                    doc, content=body, append=append, find=find, replace=replace, section=section
                )
            if scope is not None:
                doc.scope = scope
                doc.preserved_frontmatter.pop("scope", None)
            if pinned is not None:
                doc.pinned = pinned
                doc.preserved_frontmatter.pop("pinned", None)
            if status is not None:
                doc.status = status
                doc.extra_frontmatter.pop("status", None)
            for key, value in (("valid_from", valid_from), ("valid_until", valid_until)):
                if value is not None:
                    setattr(doc, key, _parse_day(value))
                    doc.preserved_frontmatter.pop(key, None)
            if tags is not None:
                doc.tags = list(dict.fromkeys(t.strip() for t in tags if t.strip()))
            if remove_tags:
                dropped = {t.strip().lower() for t in remove_tags}
                doc.tags = [t for t in doc.tags if t.lower() not in dropped]
            if add_tags:
                present = {t.lower() for t in doc.tags}
                doc.tags += [
                    t for t in dict.fromkeys(a.strip() for a in add_tags) if t and t.lower() not in present
                ]
            if applies_to is not None:
                doc.applies_to = list(dict.fromkeys(a.strip() for a in applies_to if a.strip()))
            if origin is not None:
                doc.origin = self._shareable(origin)
            if relations is not None:
                doc.relations = relations
            if kind is not None:
                doc.kind = kind or None
                doc.extra_frontmatter.pop("kind", None)
            if occurred_at is not None:
                doc.occurred_at = _parse_occurred_at(occurred_at)
            if extra_frontmatter is not None:
                doc.extra_frontmatter = {**doc.extra_frontmatter, **extra_frontmatter}
            if aliases is not None:
                doc.aliases = _names(aliases)
                doc.extra_frontmatter.pop("aliases", None)
            if code_refs is not None:
                doc.code_refs = code_refs
                doc.extra_frontmatter.pop("code_refs", None)
            if edits_body or code_refs:  # whoever writes this knows what the code looks like
                renew_code_refs(doc, workspace)
            doc.verified_by = known_name(by)

        return self.mutate(
            doc_path,
            _apply,
            touch_verified=True,
            allow_secrets=allow_secrets,
            expected_hash=expected_hash,
        )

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
            only_case_differs = _is_case_variant(src_fs, dst_fs)
            if dst_fs.exists() and not only_case_differs:
                raise DocExistsError(f"Destination already exists: {dst_norm}")
            if only_case_differs and posixpath.dirname(src_norm) != posixpath.dirname(dst_norm):
                raise ValueError(
                    f"{posixpath.dirname(dst_norm)!r} is the same folder as "
                    f"{posixpath.dirname(src_norm)!r} on this disk. To change the case of a "
                    "folder, move its notes to a folder with another name first."
                )

            others = set(self.iter_doc_paths()) - {src_norm}
            before = NoteNames({*others, src_norm})
            after = NoteNames({*others, dst_norm})

            doc = self.read(src_norm)
            head = _verbatim_head(doc)
            # Links to itself first, then its relative ./ and ../ links to other notes
            doc.body, _ = rewrite_links_in_body(
                doc.body, src_norm, dst_norm, src_norm, before, after
            )
            doc.body, _ = rewrite_outgoing_relative_links(doc.body, src_norm, dst_norm)
            doc.path = dst_norm
            doc.updated_at = self._now_iso()

            text = serialize_markdown(doc) if head is None else head + doc.body
            atomic_write_text(src_fs if only_case_differs else dst_fs, text)

            rewritten = self._redirect_links(others, src_norm, dst_norm, before, after)
            migrated = migrate_ledger_path(self.config.votes_log_path, src_norm, dst_norm)
            UsageLog(self.config).rename(src_norm, dst_norm)
            if only_case_differs:
                src_fs.rename(dst_fs)
                self.git.forget(src_norm)
                touched = [dst_norm, *rewritten]
            else:
                src_fs.unlink()
                self._prune_empty_parents(src_fs.parent)
                touched = [src_norm, dst_norm, *rewritten]

            self.git.maybe_auto_commit(f"kovara: mv {src_norm} -> {dst_norm}", touched)
            return MoveReport(self.read(dst_norm), rewritten, migrated)

    def _redirect_links(
        self, others: Iterable[str], src: str, dst: str, before: NoteNames, after: NoteNames
    ) -> list[str]:
        """Let links to ``src`` in the other notes point to ``dst`` and return the changed notes."""
        rewritten: list[str] = []
        for other_path in sorted(others):
            if not self._mentions(other_path, src):
                continue
            other = self.read(other_path)
            try:
                head = _verbatim_head(other)
            except FrontmatterError:
                continue  # not UTF-8: lint reports it, rewriting would corrupt it
            relations: list[Relation] = []
            for rel in other.relations:
                if before.resolve(rel.target) == src and after.resolve(rel.target) != dst:
                    rel = rel.model_copy(update={"target": dst})
                if all((rel.type, rel.target) != (r.type, r.target) for r in relations):
                    relations.append(rel)
            body, body_changed = rewrite_links_in_body(
                other.body, src, dst, other.path, before, after
            )
            if relations != other.relations or body_changed:
                other.relations = relations
                other.body = body
                other.updated_at = self._now_iso()
                atomic_write_text(
                    self.resolve_fs_path(other.path),
                    serialize_markdown(other) if head is None else head + body,
                )
                rewritten.append(other.path)
        return rewritten

    def merge(
        self,
        src_path: str,
        dst_path: str,
        *,
        body: str | None = None,
        summary: str | None = None,
        dry_run: bool = False,
    ) -> MoveReport:
        """Put the text of ``src`` at the end of ``dst``, or ``body`` in place of both.

        Links, votes, tags and names of ``src`` carry over. It is removed last, so a crash midway
        leaves a duplicate, never a loss.
        """
        src_norm = normalize_doc_path(src_path)
        dst_norm = normalize_doc_path(dst_path)
        if src_norm == dst_norm:
            raise ValueError("Cannot merge a note into itself.")
        reject_new_secrets(f"{summary or ''}\n{body or ''}")
        with vault_file_lock(self.config.lock_path):
            src, dst = self.read_for_update(src_norm), self.read_for_update(dst_norm)
            if dst.status != "active" and src.status == "active":
                raise ValueError(
                    f"{dst_norm} is {dst.status}, so searches would no longer find the text of "
                    f"{src_norm}. Merge into a note that is still current."
                )
            others = set(self.iter_doc_paths()) - {src_norm, dst_norm}
            before = NoteNames({*others, src_norm, dst_norm})
            after = NoteNames({*others, dst_norm})
            if body is None:
                added, _ = rewrite_outgoing_relative_links(src.body, src_norm, dst_norm)
                added = added.strip().removeprefix(f"# {src.title}\n").strip()
                body = f"{dst.body.rstrip()}\n\n## {src.title}\n\n{added}\n"
            dst.body, _ = rewrite_links_in_body(body, src_norm, dst_norm, dst_norm, before, after)
            if summary is not None:
                dst.summary = summary.strip()
            _take_over_metadata(dst, src)
            dst.updated_at = self._now_iso()
            if dry_run:
                return MoveReport(dst, [])

            ledger = VoteLedger(read_ledger(self.config.votes_log_path))
            at = self._clock_now()
            still_open = [
                event
                for note in (self.read(src_norm), self.read(dst_norm))
                for group in judge(
                    note, body_hash(note.body), ledger.of(note.path, note.id), at=at
                ).open
                for event in group
            ]
            atomic_write_text(self.resolve_fs_path(dst_norm), serialize_markdown(dst))
            rewritten = self._redirect_links(others, src_norm, dst_norm, before, after)
            migrated = migrate_ledger_path(
                self.config.votes_log_path, src_norm, dst_norm, dst.id, still_open
            )
            UsageLog(self.config).rename(src_norm, dst_norm)
            src_fs = self.resolve_fs_path(src_norm)
            src_fs.unlink()
            self._prune_empty_parents(src_fs.parent)
            self.git.maybe_auto_commit(
                f"kovara: merge {src_norm} into {dst_norm}", [src_norm, dst_norm, *rewritten]
            )
            return MoveReport(self.read(dst_norm), rewritten, migrated)

    def supersede(self, new_path: str, old_path: str, *, note: str | None = None) -> KnowledgeDoc:
        """Mark ``old`` as replaced by ``new``, which every reader of ``old`` is then sent to."""
        old_norm = normalize_doc_path(old_path)
        with vault_file_lock(self.config.lock_path):
            new, old = self.read(new_path), self.read_for_update(old_norm)
            if new.status != "active" or any(
                r.type == "supersedes" and r.target == new.path for r in old.relations
            ):
                raise ValueError(
                    f"{new.path} is {'superseded' if new.status == 'active' else new.status} "
                    f"itself, so it cannot supersede {old_norm}."
                )
            doc = self.add_relation(new.path, old_norm, rel_type="supersedes", note=note)
            self.update(old_norm, status="superseded")
            return doc

    def _mentions(self, doc_path: str, target: str) -> bool:
        """Whether a note may link to ``target``: every way to write the link has its file name."""
        text = self.resolve_fs_path(doc_path).read_text(encoding="utf-8", errors="replace")
        return note_name(target) in text.lower().replace("_", "-")

    def empty_dirs(self) -> list[str]:
        """Folders that hold nothing but other empty folders, apart from Finder/Explorer files."""
        contents: dict[str, tuple[list[str], list[str]]] = {}
        for dirpath, dirnames, filenames in os.walk(self.root):
            rel = Path(dirpath).relative_to(self.root).as_posix()
            contents[rel] = (list(dirnames), filenames)
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        contents.pop(".", None)

        empty: set[str] = set()
        for folder in sorted(contents, reverse=True):  # subfolders before their parents
            dirnames, filenames = contents[folder]
            if _FOLDER_JUNK.issuperset(filenames) and all(
                f"{folder}/{name}" in empty for name in dirnames
            ):
                empty.add(folder)
        return sorted(empty)

    def prune_empty_dirs(self) -> list[str]:
        """Remove the folders listed by ``empty_dirs``."""
        with vault_file_lock(self.config.lock_path):
            return sorted(
                folder
                for folder in reversed(self.empty_dirs())
                if _remove_empty_dir(self.root / folder)
            )

    def _prune_empty_parents(self, directory: Path) -> None:
        root_resolved = self.root.resolve()
        cur = directory.resolve()
        while cur != root_resolved and root_resolved in cur.parents and _remove_empty_dir(cur):
            cur = cur.parent
