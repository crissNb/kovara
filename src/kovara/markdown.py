"""Markdown frontmatter parsing, serialization, path normalization, sections, and link rewriting."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import posixpath
import re
import shutil
import tempfile
from collections.abc import Iterable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml

from kovara.links import NoteNames
from kovara.models import (
    BUILTIN_KINDS,
    CodeRef,
    FrontmatterIssue,
    KnowledgeDoc,
    Origin,
    Relation,
    SectionInfo,
    Votes,
)

# About 8 times faster; missing where PyYAML was built without libyaml
_FAST_YAML = getattr(yaml, "CSafeLoader", None)

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
_H1_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_UNCLOSED_FRONTMATTER_RE = re.compile(r"^---\r?\n[A-Za-z_][\w-]*:")
_SCOPE_LINE_RE = re.compile(r"^\s*scope:\s*[\"']?([\w-]+)", re.MULTILINE)
# CommonMark: the info string of a backtick fence cannot itself contain backticks
_FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}(?=[^`]*$)|~{3,})")
FOLDER_NOTE = "_index.md"
# Not "today", "now" or "recently": those are mostly used in a general sense
_RELATIVE_DATE_RE = re.compile(
    r"\b(?:yesterday|tomorrow|earlier today|this morning"
    r"|(?:last|next) (?:week|month|year|quarter|sprint|(?:mon|tues|wednes|thurs|fri|satur|sun)day)"
    r"|(?:\d+|a few|several|two|three) (?:days|weeks|months|years) ago)\b",
    re.IGNORECASE,
)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
_MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")

_KINDS = BUILTIN_KINDS
_STATUSES = ("active", "superseded", "retracted", "archived")
_VALID_REL_TYPES = {"related", "depends_on", "supersedes", "contradicts", "part_of", "wikilink"}
_KNOWN_FM_KEYS = {
    "title",
    "summary",
    "scope",
    "pinned",
    "tags",
    "origin",
    "applies_to",
    "relations",
    "votes",
    "created_at",
    "updated_at",
    "verified_at",
    "occurred_at",
    "status",
    "valid_from",
    "valid_until",
    "id",
    "kind",
    "aliases",
    "code_refs",
    "author",
    "verified_by",
}


class FrontmatterError(ValueError):
    """Frontmatter that cannot be saved without losing information."""

    def __init__(self, path: str, issue: FrontmatterIssue) -> None:
        where = f" at line {issue.line}, column {issue.column}" if issue.line else ""
        super().__init__(f"Invalid frontmatter in {path}{where}: {issue.message}")
        self.path = path
        self.issue = issue


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def time_of(mtime_ns: int) -> str:
    """The modification time of a file in the format of note timestamps."""
    return datetime.fromtimestamp(mtime_ns // 10**9, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def edit_hash(raw_markdown: str) -> str:
    """Identify what a note says, ignoring votes and checks, which never conflict with an edit."""
    head = _FRONTMATTER_RE.match(raw_markdown)
    said, meta = raw_markdown, _load_frontmatter(head.group(1), []) if head else {}
    if head and meta:
        for key in ("votes", "verified_at", "verified_by"):
            meta.pop(key, None)
        if isinstance(origin := meta.get("origin"), dict):
            origin.pop("head_commit", None)
        if refs := _parse_code_refs(meta.get("code_refs")):
            meta["code_refs"] = [ref.path for ref in refs]
        said = json.dumps(meta, default=_normalize_timestamp) + raw_markdown[head.end() :]
    return hashlib.sha256(said.encode("utf-8")).hexdigest()[:24]


def body_hash(body: str) -> str:
    """Identify the text of a note without its metadata."""
    return hashlib.sha256(body.strip().encode("utf-8")).hexdigest()[:16]


def _normalize_timestamp(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = val.astimezone(UTC) if val.tzinfo else val.replace(tzinfo=UTC)
        return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    if isinstance(val, date):
        return f"{val.isoformat()}T00:00:00Z"
    text = str(val).strip()
    return text or None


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
    target = target.split("#", 1)[0].strip()
    if not target:
        return None
    target = target.replace("\\", "/")

    if target.startswith(("./", "../")):
        base_dir = posixpath.dirname(source_doc_path)
        joined = posixpath.normpath(posixpath.join(base_dir, target))
        try:
            return normalize_doc_path(joined)
        except ValueError:
            return None

    try:
        return normalize_doc_path(target.lstrip("/"))
    except ValueError:
        return None


def is_folder_note(path: str) -> bool:
    """Whether the note is an ``_index.md``, which describes its folder."""
    return path.rsplit("/", 1)[-1] == FOLDER_NOTE


def relative_dates(body: str) -> list[tuple[int, str]]:
    """Line and text of words like "yesterday", which mean nothing later; code is skipped."""
    found: list[tuple[int, str]] = []
    line = 1
    for is_code, text in _split_code_segments(body):
        if not is_code:
            found += [
                (line + text.count("\n", 0, m.start()), m.group(0))
                for m in _RELATIVE_DATE_RE.finditer(text)
            ]
        line += text.count("\n")
    return found


def _split_code_segments(markdown: str) -> list[tuple[bool, str]]:
    """Split Markdown into (is_code, text) segments handling nested >=3 backtick/tilde fences."""
    segments: list[tuple[bool, str]] = []
    lines = markdown.splitlines(keepends=True)
    buf: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    def _flush_prose() -> None:
        if not buf:
            return
        chunk = "".join(buf)
        buf.clear()
        pos = 0
        for m in _INLINE_CODE_RE.finditer(chunk):
            if m.start() > pos:
                segments.append((False, chunk[pos : m.start()]))
            segments.append((True, m.group(0)))
            pos = m.end()
        if pos < len(chunk):
            segments.append((False, chunk[pos:]))

    for line in lines:
        if not in_fence:
            m = _FENCE_OPEN_RE.match(line)
            if m:
                _flush_prose()
                in_fence = True
                fence_char = m.group(1)[0]
                fence_len = len(m.group(1))
                buf.append(line)
            else:
                buf.append(line)
        else:
            buf.append(line)
            stripped = line.strip()
            if (
                len(stripped) >= fence_len
                and set(stripped) == {fence_char}
            ):
                segments.append((True, "".join(buf)))
                buf.clear()
                in_fence = False

    if buf:
        if in_fence:
            segments.append((True, "".join(buf)))
        else:
            _flush_prose()
    return segments


def _may_be_note_link(url: str) -> bool:
    if url.startswith(("http://", "https://", "mailto:", "#")):
        return False
    base = url.split("#", 1)[0]
    return base.endswith(".md") or base.startswith(("./", "../"))


def extract_inline_links(body: str, source_doc_path: str) -> list[str]:
    """Extract canonical vault paths referenced via [[wikilinks]] or relative .md links."""
    found: list[str] = []
    seen: set[str] = set()

    for is_code, seg in _split_code_segments(body):
        if is_code:
            continue
        for match in _WIKILINK_RE.finditer(seg):
            resolved = resolve_link_target(source_doc_path, match.group(1))
            if resolved and resolved != source_doc_path and resolved not in seen:
                seen.add(resolved)
                found.append(resolved)

        for match in _MD_LINK_RE.finditer(seg):
            raw = match.group(2)
            if not _may_be_note_link(raw):
                continue
            resolved = resolve_link_target(source_doc_path, raw)
            if resolved and resolved != source_doc_path and resolved not in seen:
                seen.add(resolved)
                found.append(resolved)

    return found


def body_start_line(raw_markdown: str) -> int:
    """First line (1-based) after the YAML frontmatter."""
    match = _FRONTMATTER_RE.match(raw_markdown)
    return raw_markdown[: match.end()].count("\n") + 1 if match else 1


def _simplify_heading(text: str) -> str:
    return text.strip().lstrip("#").strip().lower().replace("_", " ").replace("-", " ")


def same_heading(heading: str, query: str) -> bool:
    return _simplify_heading(heading) == _simplify_heading(query)


def heading_level(line: str) -> int:
    match = _HEADING_RE.match(line)
    return len(match.group(1)) if match else 0


def match_section(doc: KnowledgeDoc, query: str) -> SectionInfo | None:
    """Find a section by heading: exact first, then as part of the heading or its breadcrumb."""
    wanted = _simplify_heading(query)
    sections = extract_sections(doc.raw, fallback_title=doc.title) if wanted else []
    for section in sections:
        if _simplify_heading(section.heading) == wanted:
            return section
    for section in sections:
        if wanted in _simplify_heading(section.breadcrumb):
            return section
    return None


def extract_sections(raw_markdown: str, fallback_title: str = "") -> list[SectionInfo]:
    """Extract heading-delimited section line spans (1-indexed over raw file lines)."""
    lines = raw_markdown.splitlines()
    if not lines:
        return []

    body_start_idx = body_start_line(raw_markdown) - 1

    in_fence = False
    fence_char = ""
    fence_len = 0
    headings: list[tuple[int, int, str]] = []  # (0-based line_idx, level, text)

    for idx in range(body_start_idx, len(lines)):
        line = lines[idx]
        if not in_fence:
            fm = _FENCE_OPEN_RE.match(line)
            if fm:
                in_fence = True
                fence_char = fm.group(1)[0]
                fence_len = len(fm.group(1))
                continue
            hm = _HEADING_RE.match(line)
            if hm:
                headings.append((idx, len(hm.group(1)), hm.group(2).strip()))
        else:
            stripped = line.strip()
            if len(stripped) >= fence_len and set(stripped) == {fence_char}:
                in_fence = False

    sections: list[SectionInfo] = []
    if not headings:
        body_text = "\n".join(lines[body_start_idx:]).strip()
        if body_text:
            sections.append(
                SectionInfo(
                    heading=fallback_title or "Overview",
                    breadcrumb=fallback_title or "Overview",
                    level=1,
                    start_line=body_start_idx + 1,
                    end_line=len(lines),
                    body=body_text,
                )
            )
        return sections

    # Intro content before the first heading
    first_h_idx = headings[0][0]
    if first_h_idx > body_start_idx:
        intro_text = "\n".join(lines[body_start_idx:first_h_idx]).strip()
        if intro_text:
            sections.append(
                SectionInfo(
                    heading=fallback_title or "Overview",
                    breadcrumb=fallback_title or "Overview",
                    level=1,
                    start_line=body_start_idx + 1,
                    end_line=first_h_idx,
                    body=intro_text,
                )
            )

    stack: list[tuple[int, str]] = []
    for i, (line_idx, level, text) in enumerate(headings):
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, text))
        breadcrumb = " > ".join(item[1] for item in stack)

        # Own direct body ends at next heading of any level; full subtree span ends at next <= level
        next_any_idx = headings[i + 1][0] if i + 1 < len(headings) else len(lines)
        end_subtree = len(lines)
        for j in range(i + 1, len(headings)):
            if headings[j][1] <= level:
                end_subtree = headings[j][0]
                break

        direct_body = "\n".join(lines[line_idx:next_any_idx]).strip()
        sections.append(
            SectionInfo(
                heading=text,
                breadcrumb=breadcrumb,
                level=level,
                start_line=line_idx + 1,
                end_line=end_subtree,
                body=direct_body,
            )
        )
    return sections


def _infer_title(path: str, body: str) -> str:
    h1 = _H1_RE.search(body)
    if h1:
        return h1.group(1).strip()
    stem = path.rsplit("/", 1)[-1].removesuffix(".md")
    return stem.replace("-", " ").replace("_", " ").strip().title()


def _parse_relations(
    raw_relations: Any, doc_path: str, issues: list[FrontmatterIssue]
) -> list[Relation]:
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
            raw_type = None
            if rel_type not in _VALID_REL_TYPES:
                raw_type, rel_type = rel_type, "related"
                issues.append(
                    FrontmatterIssue(
                        message=(
                            f"unknown relation type {raw_type!r} (valid: "
                            f"{', '.join(sorted(_VALID_REL_TYPES - {'wikilink'}))})"
                        )
                    )
                )
            note = str(item["note"]).strip() if item.get("note") else None
            parsed.append(
                Relation(
                    target=target,
                    type=rel_type,  # type: ignore[arg-type]
                    note=note,
                    source="frontmatter",
                    raw_type=raw_type,
                )
            )
    return parsed


def _parse_code_refs(raw: Any) -> list[CodeRef] | None:
    """References written as paths or as mappings with a hash; None if this is something else."""
    refs: list[CodeRef] = []
    for item in raw if isinstance(raw, list) else [raw]:
        path = item.get("path") if isinstance(item, dict) else item
        if not isinstance(path, str) or not path.strip():
            return None
        saved = item.get("hash") if isinstance(item, dict) else None
        refs.append(CodeRef(path=path.strip(), hash=str(saved) if saved else None))
    return refs


def _parse_names(raw: Any) -> list[str] | None:
    """One name or a list of names; None if this is something else."""
    names = [raw] if isinstance(raw, str) else raw
    if not isinstance(names, list) or not all(isinstance(n, (str, int, float)) for n in names):
        return None
    return list(dict.fromkeys(filter(None, (str(n).strip() for n in names))))


def _parse_origin(raw_origin: Any) -> Origin | None:
    if isinstance(raw_origin, dict):
        origin = Origin(
            repo=str(raw_origin["repo"]).strip() if raw_origin.get("repo") else None,
            root_commit=(
                str(raw_origin["root_commit"]).strip() if raw_origin.get("root_commit") else None
            ),
            path=str(raw_origin["path"]).strip() if raw_origin.get("path") else None,
            captured_at=_normalize_timestamp(raw_origin.get("captured_at")),
            head_commit=str(raw_origin["head_commit"]) if raw_origin.get("head_commit") else None,
        )
        if any((origin.repo, origin.root_commit, origin.path)):
            return origin
    elif isinstance(raw_origin, str) and raw_origin.strip():
        return Origin(repo=raw_origin.strip())
    return None


def _safe_nonneg_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (ValueError, TypeError):
        return 0


def _parse_votes(raw_votes: Any) -> Votes:
    if isinstance(raw_votes, dict):
        up, down, resolved = (_safe_nonneg_int(raw_votes.get(k)) for k in ("up", "down", "resolved"))
        return Votes(up=up, down=down, resolved=min(resolved, down))
    return Votes()


def _load_yaml(text: str) -> Any:
    if _FAST_YAML is not None:
        try:
            return yaml.load(text, _FAST_YAML)
        except yaml.YAMLError:
            pass  # the Python loader has the last word, and describes problems better
    return yaml.safe_load(text)


def _load_frontmatter(yaml_block: str, issues: list[FrontmatterIssue]) -> dict[str, Any]:
    try:
        loaded = _load_yaml(yaml_block)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        issues.append(
            FrontmatterIssue(
                message=getattr(exc, "problem", None) or str(exc),
                # Marks are 0-based and the block starts on the second line of the file
                line=mark.line + 2 if mark else None,
                column=mark.column + 1 if mark else None,
                fatal=True,
            )
        )
    else:
        if loaded is None or isinstance(loaded, dict):
            return loaded or {}
        issues.append(
            FrontmatterIssue(
                message="frontmatter must be a mapping of keys to values", line=2, column=1, fatal=True
            )
        )
    # Keep a private note private even though the rest of its metadata is unreadable
    scope = _SCOPE_LINE_RE.search(yaml_block)
    return {"scope": scope.group(1)} if scope else {}


def _parse_bool(value: Any) -> bool | None:
    if value is None:
        return False
    if isinstance(value, (bool, int)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"true", "yes", "on", "1"}:
        return True
    if text in {"false", "no", "off", "0", ""}:
        return False
    return None


def parse_markdown(
    path: str,
    raw_text: str,
    *,
    strict: bool = False,
    allowed_kinds: Iterable[str] | None = None,
) -> KnowledgeDoc:
    """Parse a Markdown document (with or without YAML frontmatter) into a KnowledgeDoc.

    Problems are collected in ``frontmatter_issues``; ``strict`` raises on the first one.
    """
    norm_path = normalize_doc_path(path)
    raw_text = raw_text.removeprefix("\ufeff")
    meta: dict[str, Any] = {}
    issues: list[FrontmatterIssue] = []
    preserved: dict[str, Any] = {}
    body = raw_text

    match = _FRONTMATTER_RE.match(raw_text)
    if match:
        body = raw_text[match.end() :]
        meta = _load_frontmatter(match.group(1), issues)
    elif _UNCLOSED_FRONTMATTER_RE.match(raw_text):
        issues.append(
            FrontmatterIssue(
                message="frontmatter has no closing '---' line", line=1, column=1, fatal=True
            )
        )

    title = str(meta.get("title") or "").strip() or _infer_title(norm_path, body)
    summary = str(meta.get("summary") or "").strip()

    scope = str(meta.get("scope") or "global").strip().lower()
    if scope not in ("global", "project"):
        # Fail closed: an unrecognized scope must not surface in every repository
        preserved["scope"] = meta["scope"]
        issues.append(FrontmatterIssue(message=f"unknown scope {scope!r} (use global or project)"))
        scope = "project"

    pinned = _parse_bool(meta.get("pinned"))
    if pinned is None:
        preserved["pinned"] = meta["pinned"]
        issues.append(FrontmatterIssue(message=f"pinned must be true or false: {meta['pinned']!r}"))
        pinned = False

    # Many vaults use these names for properties of their own, such as "status: evergreen" or
    # "kind: book". Those stay as they are.
    own: dict[str, Any] = {}

    def choice(key: str, allowed: tuple[str, ...]) -> str | None:
        value = str(meta.get(key) or "").strip().lower()
        if not value or value in allowed:
            return value or None
        own[key] = meta[key]
        if meant := difflib.get_close_matches(value, allowed, n=1, cutoff=0.8):
            issues.append(
                FrontmatterIssue(message=f"unknown {key} {value!r} (did you mean {meant[0]!r}?)")
            )
        return None

    kinds = (
        _KINDS
        if allowed_kinds is None
        else tuple(dict.fromkeys(str(k).strip().lower() for k in allowed_kinds if str(k).strip()))
    )
    status = choice("status", _STATUSES) or "active"
    kind = choice("kind", kinds)

    names: dict[str, str | None] = {}
    for key in ("id", "author", "verified_by"):
        value = meta.get(key)
        names[key] = value if isinstance(value, str) and value.strip() else None
        if value and names[key] is None:
            own[key] = value
    aliases = _parse_names(meta.get("aliases") or [])
    code_refs = _parse_code_refs(meta.get("code_refs") or [])
    own |= {
        key: meta[key]
        for key, value in (("aliases", aliases), ("code_refs", code_refs))
        if value is None
    }

    validity: dict[str, str | None] = {"valid_from": None, "valid_until": None}
    for key in validity:
        if (value := meta.get(key)) in (None, ""):
            continue
        if isinstance(value, datetime):
            validity[key] = _normalize_timestamp(value)
        elif isinstance(value, date):
            validity[key] = value.isoformat()
        else:
            text = str(value).strip()
            if len(text) > 10 and ("T" in text or " " in text):
                try:
                    validity[key] = _normalize_timestamp(datetime.fromisoformat(text))
                    continue
                except ValueError:
                    pass
            try:
                date.fromisoformat(text[:10])
                validity[key] = text
            except ValueError:
                preserved[key] = value
                issues.append(FrontmatterIssue(message=f"{key} must be a date: {value!r}"))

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
    relations = _parse_relations(meta.get("relations"), norm_path, issues)
    inline_links = extract_inline_links(body, norm_path)
    votes = _parse_votes(meta.get("votes"))

    created_at = _normalize_timestamp(meta.get("created_at"))
    updated_at = _normalize_timestamp(meta.get("updated_at"))
    verified_at = _normalize_timestamp(meta.get("verified_at"))
    occurred_at = _normalize_timestamp(meta.get("occurred_at"))

    extra_fm = {
        k: (_normalize_timestamp(v) if isinstance(v, (datetime, date)) else v)
        for k, v in meta.items()
        if k not in _KNOWN_FM_KEYS
    } | own

    if strict and issues:
        raise FrontmatterError(norm_path, issues[0])

    return KnowledgeDoc(
        path=norm_path,
        title=title,
        id=names["id"],
        summary=summary,
        kind=kind,  # type: ignore[arg-type]
        scope=scope,  # type: ignore[arg-type]
        pinned=pinned,
        status=status,  # type: ignore[arg-type]
        valid_from=validity["valid_from"],
        valid_until=validity["valid_until"],
        tags=tags,
        aliases=aliases or [],
        origin=origin,
        applies_to=applies_to,
        code_refs=code_refs or [],
        relations=relations,
        inline_links=inline_links,
        votes=votes,
        created_at=created_at,
        updated_at=updated_at,
        verified_at=verified_at,
        occurred_at=occurred_at,
        author=names["author"],
        verified_by=names["verified_by"],
        extra_frontmatter=extra_fm,
        body=body,
        raw=raw_text,
        frontmatter_issues=issues,
        preserved_frontmatter=preserved,
    )


def serialize_markdown(doc: KnowledgeDoc) -> str:
    """Serialize a KnowledgeDoc into clean Markdown while preserving unknown frontmatter keys."""
    fm: dict[str, Any] = {
        "title": doc.title,
    }
    if doc.id:
        fm["id"] = doc.id
    if doc.summary:
        fm["summary"] = doc.summary
    if doc.kind:
        fm["kind"] = doc.kind
    fm["scope"] = doc.preserved_frontmatter.get("scope", doc.scope)
    if doc.pinned:
        fm["pinned"] = True
    elif "pinned" in doc.preserved_frontmatter:
        fm["pinned"] = doc.preserved_frontmatter["pinned"]
    if doc.status != "active":
        fm["status"] = doc.status
    for key in ("valid_from", "valid_until"):
        if value := getattr(doc, key) or doc.preserved_frontmatter.get(key):
            fm[key] = value
    if doc.tags:
        fm["tags"] = list(dict.fromkeys(doc.tags))
    if doc.aliases:
        fm["aliases"] = doc.aliases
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
        if doc.origin.head_commit:
            origin_dict["head_commit"] = doc.origin.head_commit
        fm["origin"] = origin_dict
    if doc.applies_to:
        fm["applies_to"] = list(dict.fromkeys(doc.applies_to))
    if doc.code_refs:
        fm["code_refs"] = [
            {"path": ref.path, "hash": ref.hash} if ref.hash else ref.path for ref in doc.code_refs
        ]
    if doc.relations:
        rel_items: list[dict[str, str]] = []
        for rel in doc.relations:
            if rel.source != "frontmatter":
                continue
            entry: dict[str, str] = {"target": rel.target, "type": rel.raw_type or rel.type}
            if rel.note:
                entry["note"] = rel.note
            rel_items.append(entry)
        if rel_items:
            fm["relations"] = rel_items
    fm["votes"] = {"up": doc.votes.up, "down": doc.votes.down}
    if doc.votes.resolved:
        fm["votes"]["resolved"] = doc.votes.resolved
    if doc.created_at:
        fm["created_at"] = doc.created_at
    if doc.updated_at:
        fm["updated_at"] = doc.updated_at
    if doc.verified_at:
        fm["verified_at"] = doc.verified_at
    if doc.occurred_at:
        fm["occurred_at"] = doc.occurred_at
    if doc.author:
        fm["author"] = doc.author
    if doc.verified_by:
        fm["verified_by"] = doc.verified_by
    for key, val in doc.extra_frontmatter.items():
        if key not in fm:
            fm[key] = val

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


def _replace_group(match: re.Match[str], group_index: int, replacement: str) -> str:
    full = match.group(0)
    g_start = match.start(group_index) - match.start(0)
    g_end = match.end(group_index) - match.start(0)
    return full[:g_start] + replacement + full[g_end:]


def rewrite_links_in_body(
    body: str,
    old_target: str,
    new_target: str,
    current_doc_path: str,
    before: NoteNames | None = None,
    after: NoteNames | None = None,
) -> tuple[str, bool]:
    """Point links to a moved note at its new path (skipping code blocks).

    ``before`` and ``after`` are the vault's notes around the move. They are needed to follow short
    links like [[name]]; one that still finds the note afterwards stays as written.
    """
    before, after = before or NoteNames(), after or NoteNames()
    old_norm = normalize_doc_path(old_target)
    new_norm = normalize_doc_path(new_target)
    new_stem = new_norm.removesuffix(".md")
    changed = False

    def _needs_rewrite(raw_ref: str) -> bool:
        target = resolve_link_target(current_doc_path, raw_ref)
        if target is None or before.resolve(target) != old_norm:
            return False
        return after.resolve(target) != new_norm

    def _replace_wikilink(match: re.Match[str]) -> str:
        nonlocal changed
        raw_ref = match.group(1)
        if _needs_rewrite(raw_ref):
            changed = True
            replacement = new_norm if raw_ref.strip().endswith(".md") else new_stem
            return _replace_group(match, 1, replacement)
        return match.group(0)

    def _replace_mdlink(match: re.Match[str]) -> str:
        nonlocal changed
        raw_ref = match.group(2)
        if _may_be_note_link(raw_ref) and _needs_rewrite(raw_ref):
            changed = True
            anchor = ""
            if "#" in raw_ref:
                anchor = "#" + raw_ref.split("#", 1)[1]
            cur_dir = posixpath.dirname(current_doc_path)
            rel_path = posixpath.relpath(new_norm, cur_dir or ".")
            if not rel_path.startswith("."):
                rel_path = f"./{rel_path}"
            return _replace_group(match, 2, f"{rel_path}{anchor}")
        return match.group(0)

    out_parts: list[str] = []
    for is_code, seg in _split_code_segments(body):
        if is_code:
            out_parts.append(seg)
        else:
            seg = _WIKILINK_RE.sub(_replace_wikilink, seg)
            seg = _MD_LINK_RE.sub(_replace_mdlink, seg)
            out_parts.append(seg)
    return "".join(out_parts), changed


def rewrite_outgoing_relative_links(
    body: str,
    old_doc_path: str,
    new_doc_path: str,
) -> tuple[str, bool]:
    """Recompute relative ./ and ../ links inside a moved document itself."""
    old_norm = normalize_doc_path(old_doc_path)
    new_norm = normalize_doc_path(new_doc_path)
    if posixpath.dirname(old_norm) == posixpath.dirname(new_norm):
        return body, False

    new_dir = posixpath.dirname(new_norm)
    changed = False

    def _replace_wikilink(match: re.Match[str]) -> str:
        nonlocal changed
        raw_ref = match.group(1).strip()
        resolved = resolve_link_target(old_norm, raw_ref)
        if not raw_ref.startswith(("./", "../")) or not resolved:
            return match.group(0)
        changed = True
        full_path = resolved if raw_ref.endswith(".md") else resolved.removesuffix(".md")
        return _replace_group(match, 1, full_path)

    def _replace_mdlink(match: re.Match[str]) -> str:
        nonlocal changed
        raw_ref = match.group(2)
        if not raw_ref.startswith(("./", "../")):
            return match.group(0)
        resolved = resolve_link_target(old_norm, raw_ref)
        if not resolved:
            return match.group(0)
        anchor = ""
        if "#" in raw_ref:
            anchor = "#" + raw_ref.split("#", 1)[1]
        rel_path = posixpath.relpath(resolved, new_dir or ".")
        if not rel_path.startswith("."):
            rel_path = f"./{rel_path}"
        changed = True
        return _replace_group(match, 2, f"{rel_path}{anchor}")

    out_parts: list[str] = []
    for is_code, seg in _split_code_segments(body):
        if is_code:
            out_parts.append(seg)
        else:
            seg = _WIKILINK_RE.sub(_replace_wikilink, seg)
            out_parts.append(_MD_LINK_RE.sub(_replace_mdlink, seg))
    return "".join(out_parts), changed


def atomic_write_text(file_path: Path, content: str) -> None:
    """Safely write text to disk atomically using a unique sibling temp file."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{file_path.name}.",
        suffix=".tmp",
        dir=str(file_path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        if file_path.exists():
            shutil.copymode(file_path, tmp_path)
        os.replace(tmp_path, file_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
