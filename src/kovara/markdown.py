"""Markdown frontmatter parsing, serialization, path normalization, and link extraction."""

from __future__ import annotations

import os
import posixpath
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from kovara.models import KnowledgeDoc, Origin, Relation, Votes

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
_H1_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_FENCED_CODE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
_MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")

_VALID_REL_TYPES = {"related", "depends_on", "supersedes", "contradicts", "part_of", "wikilink"}


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_doc_path(raw_path: str) -> str:
    """Normalize a vault-relative Markdown path and reject path traversal."""
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned:
        raise ValueError("Document path cannot be empty.")
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:", cleaned):
        raise ValueError(f"Document path must be vault-relative, got: {raw_path!r}")

    norm = posixpath.normpath(cleaned)
    if norm in (".", "..") or norm.startswith("../") or "/../" in norm:
        raise ValueError(f"Path traversal is not allowed: {raw_path!r}")

    parts = [p for p in norm.split("/") if p]
    for part in parts:
        if part.startswith("."):
            raise ValueError(f"Hidden path segment not allowed in vault path: {raw_path!r}")

    if not norm.endswith(".md"):
        norm = f"{norm}.md"
    return norm


def normalize_dir_path(raw_dir: str) -> str:
    """Normalize a vault-relative directory path (empty string for root)."""
    cleaned = raw_dir.strip().replace("\\", "/").strip("/")
    if not cleaned or cleaned == ".":
        return ""
    if re.match(r"^[A-Za-z]:", cleaned):
        raise ValueError(f"Directory path must be vault-relative, got: {raw_dir!r}")
    norm = posixpath.normpath(cleaned)
    if norm in (".", "..") or norm.startswith("../") or "/../" in norm:
        raise ValueError(f"Path traversal is not allowed: {raw_dir!r}")
    for part in norm.split("/"):
        if part.startswith("."):
            raise ValueError(f"Hidden directory segment not allowed: {raw_dir!r}")
    return norm


def resolve_link_target(source_doc_path: str, raw_target: str) -> str | None:
    """Resolve a wikilink or relative markdown link into a canonical vault path."""
    target = raw_target.strip()
    if not target:
        return None
    if target.startswith(("#", "http://", "https://", "mailto:", "file://")):
        return None
    # Strip anchor fragments
    target = target.split("#", 1)[0].strip()
    if not target:
        return None
    target = target.replace("\\", "/")

    if target.startswith(("./", "../")):
        base_dir = posixpath.dirname(source_doc_path)
        joined = posixpath.normpath(posixpath.join(base_dir, target))
        if joined.startswith("..") or joined == ".":
            return None
        return joined if joined.endswith(".md") else f"{joined}.md"

    # Vault-relative path (standard for [[foo/bar]] or frontmatter targets)
    try:
        return normalize_doc_path(target.lstrip("/"))
    except ValueError:
        return None


def _strip_code_spans(markdown: str) -> str:
    without_fences = _FENCED_CODE_RE.sub("", markdown)
    return _INLINE_CODE_RE.sub("", without_fences)


def extract_inline_links(body: str, source_doc_path: str) -> list[str]:
    """Extract canonical vault paths referenced via [[wikilinks]] or relative .md links."""
    cleaned = _strip_code_spans(body)
    found: list[str] = []
    seen: set[str] = set()

    for match in _WIKILINK_RE.finditer(cleaned):
        resolved = resolve_link_target(source_doc_path, match.group(1))
        if resolved and resolved != source_doc_path and resolved not in seen:
            seen.add(resolved)
            found.append(resolved)

    for match in _MD_LINK_RE.finditer(cleaned):
        raw = match.group(1)
        if raw.startswith(("http://", "https://", "mailto:", "#")):
            continue
        # Only treat markdown-doc targets as knowledge links
        base = raw.split("#", 1)[0]
        if not base.endswith(".md") and not base.startswith(("./", "../")):
            continue
        resolved = resolve_link_target(source_doc_path, base)
        if resolved and resolved != source_doc_path and resolved not in seen:
            seen.add(resolved)
            found.append(resolved)

    return found


def _infer_title(path: str, body: str) -> str:
    h1 = _H1_RE.search(body)
    if h1:
        return h1.group(1).strip()
    stem = path.rsplit("/", 1)[-1].removesuffix(".md")
    return stem.replace("-", " ").replace("_", " ").strip().title()


def _parse_relations(raw_relations: Any, doc_path: str) -> list[Relation]:
    if not isinstance(raw_relations, list):
        return []
    parsed: list[Relation] = []
    for item in raw_relations:
        if isinstance(item, str):
            target = resolve_link_target(doc_path, item)
            if target:
                parsed.append(Relation(target=target, type="related", source="frontmatter"))
        elif isinstance(item, dict):
            raw_target = item.get("target") or item.get("path")
            if not raw_target:
                continue
            target = resolve_link_target(doc_path, str(raw_target))
            if not target:
                continue
            rel_type = str(item.get("type", "related")).strip().lower()
            if rel_type not in _VALID_REL_TYPES:
                rel_type = "related"
            note = str(item["note"]).strip() if item.get("note") else None
            parsed.append(
                Relation(
                    target=target,
                    type=rel_type,  # type: ignore[arg-type]
                    note=note,
                    source="frontmatter",
                )
            )
    return parsed


def _parse_origin(raw_origin: Any) -> Origin | None:
    if isinstance(raw_origin, dict):
        origin = Origin(
            repo=str(raw_origin["repo"]).strip() if raw_origin.get("repo") else None,
            root_commit=(
                str(raw_origin["root_commit"]).strip() if raw_origin.get("root_commit") else None
            ),
            path=str(raw_origin["path"]).strip() if raw_origin.get("path") else None,
            captured_at=(
                str(raw_origin["captured_at"]).strip() if raw_origin.get("captured_at") else None
            ),
        )
        if any((origin.repo, origin.root_commit, origin.path)):
            return origin
    elif isinstance(raw_origin, str) and raw_origin.strip():
        return Origin(repo=raw_origin.strip())
    return None


def _parse_votes(raw_votes: Any) -> Votes:
    if isinstance(raw_votes, dict):
        return Votes(
            up=max(0, int(raw_votes.get("up", 0) or 0)),
            down=max(0, int(raw_votes.get("down", 0) or 0)),
        )
    return Votes()


def parse_markdown(path: str, raw_text: str) -> KnowledgeDoc:
    """Parse a Markdown document (with or without YAML frontmatter) into a KnowledgeDoc."""
    norm_path = normalize_doc_path(path)
    meta: dict[str, Any] = {}
    body = raw_text

    match = _FRONTMATTER_RE.match(raw_text)
    if match:
        yaml_block = match.group(1)
        body = raw_text[match.end() :]
        try:
            loaded = yaml.safe_load(yaml_block)
            if isinstance(loaded, dict):
                meta = loaded
        except yaml.YAMLError:
            meta = {}

    title = str(meta.get("title") or "").strip() or _infer_title(norm_path, body)
    summary = str(meta.get("summary") or "").strip()
    raw_scope = str(meta.get("scope") or "global").strip().lower()
    scope = "project" if raw_scope == "project" else "global"

    raw_tags = meta.get("tags")
    if isinstance(raw_tags, list):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    elif isinstance(raw_tags, str):
        tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
    else:
        tags = []

    raw_applies = meta.get("applies_to")
    if isinstance(raw_applies, list):
        applies_to = [str(a).strip() for a in raw_applies if str(a).strip()]
    elif isinstance(raw_applies, str) and raw_applies.strip():
        applies_to = [raw_applies.strip()]
    else:
        applies_to = []

    origin = _parse_origin(meta.get("origin"))
    relations = _parse_relations(meta.get("relations"), norm_path)
    inline_links = extract_inline_links(body, norm_path)
    votes = _parse_votes(meta.get("votes"))

    created_at = str(meta["created_at"]) if meta.get("created_at") else None
    updated_at = str(meta["updated_at"]) if meta.get("updated_at") else None

    return KnowledgeDoc(
        path=norm_path,
        title=title,
        summary=summary,
        scope=scope,  # type: ignore[arg-type]
        tags=tags,
        origin=origin,
        applies_to=applies_to,
        relations=relations,
        inline_links=inline_links,
        votes=votes,
        created_at=created_at,
        updated_at=updated_at,
        body=body,
        raw=raw_text,
    )


def serialize_markdown(doc: KnowledgeDoc) -> str:
    """Serialize a KnowledgeDoc into clean, readable Markdown with YAML frontmatter."""
    fm: dict[str, Any] = {
        "title": doc.title,
    }
    if doc.summary:
        fm["summary"] = doc.summary
    fm["scope"] = doc.scope
    if doc.tags:
        fm["tags"] = list(dict.fromkeys(doc.tags))
    if doc.origin and any((doc.origin.repo, doc.origin.root_commit, doc.origin.path)):
        origin_dict: dict[str, str] = {}
        if doc.origin.repo:
            origin_dict["repo"] = doc.origin.repo
        if doc.origin.root_commit:
            origin_dict["root_commit"] = doc.origin.root_commit
        if doc.origin.path:
            origin_dict["path"] = doc.origin.path
        if doc.origin.captured_at:
            origin_dict["captured_at"] = doc.origin.captured_at
        fm["origin"] = origin_dict
    if doc.applies_to:
        fm["applies_to"] = list(dict.fromkeys(doc.applies_to))
    if doc.relations:
        rel_items: list[dict[str, str]] = []
        for rel in doc.relations:
            if rel.source != "frontmatter":
                continue
            entry: dict[str, str] = {"target": rel.target, "type": rel.type}
            if rel.note:
                entry["note"] = rel.note
            rel_items.append(entry)
        if rel_items:
            fm["relations"] = rel_items
    fm["votes"] = {"up": doc.votes.up, "down": doc.votes.down}
    if doc.created_at:
        fm["created_at"] = doc.created_at
    if doc.updated_at:
        fm["updated_at"] = doc.updated_at

    yaml_text = yaml.safe_dump(
        fm,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=100,
    ).strip()

    body = doc.body.lstrip("\n")
    if body and not body.endswith("\n"):
        body = f"{body}\n"
    if body:
        return f"---\n{yaml_text}\n---\n\n{body}"
    return f"---\n{yaml_text}\n---\n"


def rewrite_links_in_body(
    body: str,
    old_target: str,
    new_target: str,
    current_doc_path: str,
) -> tuple[str, bool]:
    """Rewrite [[wikilinks]] and relative .md links inside body when a doc moves."""
    old_norm = normalize_doc_path(old_target)
    new_norm = normalize_doc_path(new_target)
    new_stem = new_norm.removesuffix(".md")
    changed = False

    def _replace_wikilink(match: re.Match[str]) -> str:
        nonlocal changed
        full = match.group(0)
        raw_ref = match.group(1)
        resolved = resolve_link_target(current_doc_path, raw_ref)
        if resolved == old_norm:
            changed = True
            replacement = new_norm if raw_ref.strip().endswith(".md") else new_stem
            return full.replace(raw_ref, replacement, 1)
        return full

    def _replace_mdlink(match: re.Match[str]) -> str:
        nonlocal changed
        full = match.group(0)
        raw_ref = match.group(1)
        resolved = resolve_link_target(current_doc_path, raw_ref)
        if resolved == old_norm:
            changed = True
            anchor = ""
            if "#" in raw_ref:
                anchor = "#" + raw_ref.split("#", 1)[1]
            cur_dir = posixpath.dirname(current_doc_path)
            rel_path = posixpath.relpath(new_norm, cur_dir or ".")
            if not rel_path.startswith("."):
                rel_path = f"./{rel_path}"
            return full.replace(raw_ref, f"{rel_path}{anchor}", 1)
        return full

    updated = _WIKILINK_RE.sub(_replace_wikilink, body)
    updated = _MD_LINK_RE.sub(_replace_mdlink, updated)
    return updated, changed


def atomic_write_text(file_path: Path, content: str) -> None:
    """Safely write text to disk atomically via a sibling temp file."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = file_path.parent / f".{file_path.name}.tmp.{os.getpid()}"
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, file_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
