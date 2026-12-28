"""Core data models for Kovara."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, Field

Scope = Literal["global", "project"]
RelationType = Literal[
    "related",
    "depends_on",
    "supersedes",
    "contradicts",
    "part_of",
    "wikilink",
]
VoteDirection = Literal["up", "down"]
ReviewState = Literal["", "disputed", "needs_review"]
NoteStatus = Literal["active", "superseded", "retracted", "archived"]
NoteKind = Literal["preference", "convention", "decision", "procedure", "pitfall", "reference"]
BUILTIN_KINDS: tuple[str, ...] = (
    "preference",
    "convention",
    "decision",
    "procedure",
    "pitfall",
    "reference",
)
RetrievalSource = Literal["match", "linked", "replacement"]
LintSeverity = Literal["error", "warning", "info"]


class Origin(BaseModel):
    """Provenance metadata capturing where a knowledge note originated."""

    repo: str | None = None
    root_commit: str | None = None
    path: str | None = None
    captured_at: str | None = None
    head_commit: str | None = None  # when the note was written or last checked


class CodeRef(BaseModel):
    """File or folder that a note is about, relative to the repository it comes from."""

    path: str
    hash: str | None = None  # of the content when the note was last checked; None for folders


class Relation(BaseModel):
    """Directed semantic relationship from one knowledge note to another."""

    target: str
    type: RelationType = "related"
    note: str | None = None
    source: Literal["frontmatter", "inline"] = "frontmatter"
    # Unrecognized type as written by the user, kept so saving never rewrites it
    raw_type: str | None = Field(default=None, exclude=True)


class Votes(BaseModel):
    """Votes on a note. The counts are stored in the note itself, the rest comes from the ledger."""

    up: int = 0
    down: int = 0
    resolved: int = 0  # downvotes that were settled
    # From the dates of the votes, see ``vote_state``; None if only the counts are known
    review: ReviewState | None = Field(default=None, exclude=True)
    recent_up: float | None = Field(default=None, exclude=True)
    recent_down: float | None = Field(default=None, exclude=True)

    @property
    def net(self) -> int:
        return self.up - self.down

    @property
    def total(self) -> int:
        return self.up + self.down

    def _is(self, state: ReviewState, from_downvotes: int) -> bool:
        if self.review is not None:
            return self.review == state
        unsettled = self.down - self.resolved
        return unsettled >= from_downvotes and unsettled > self.up

    @property
    def disputed(self) -> bool:
        """Someone said the note is wrong and nobody has answered."""
        return self._is("disputed", 1) and not self.needs_review

    @property
    def needs_review(self) -> bool:
        """Several voters said that the text as it is now is wrong."""
        return self._is("needs_review", 2)

    @property
    def quality_multiplier(self) -> float:
        """Bayesian-dampened ranking multiplier in [0.45, 1.45].

        A fresh 0-vote document starts neutrally at 1.0 so new knowledge is never
        buried behind old notes, while strongly upvoted docs get a gentle lift and
        downvoted docs sink gracefully without disappearing completely. Old votes count less.
        """
        up = self.up if self.recent_up is None else self.recent_up
        down = self.down - self.resolved if self.recent_down is None else self.recent_down
        prior_up = 2.0
        prior_total = 4.0
        smoothed_rate = (up + prior_up) / (up + down + prior_total)
        confidence = math.log1p(up + down) / math.log1p(12)
        delta = (smoothed_rate - 0.5) * (0.9 + 0.35 * min(confidence, 1.0))
        return round(max(0.45, min(1.45, 1.0 + delta)), 4)


class VoteEvent(BaseModel):
    """Append-only vote audit event."""

    timestamp: str
    path: str
    note_id: str | None = None
    direction: VoteDirection | Literal["resolve"]
    reason: str | None = None
    by: str = "agent"
    origin_repo: str | None = None
    content: str | None = None  # hash of the text that was judged
    repeated: bool = Field(default=False, exclude=True)  # not counted, the voter just said so


class SectionInfo(BaseModel):
    """Heading-delimited section span inside a Markdown document."""

    heading: str
    breadcrumb: str
    level: int
    start_line: int
    end_line: int
    body: str = ""


class FrontmatterIssue(BaseModel):
    """Problem found while parsing frontmatter; fatal ones make the note read-only."""

    message: str
    line: int | None = None
    column: int | None = None
    fatal: bool = False


class KnowledgeDoc(BaseModel):
    """Parsed Markdown knowledge note."""

    path: str
    title: str
    id: str | None = None  # stays the same when the file is renamed
    summary: str = ""
    kind: str | None = None
    scope: Scope = "global"
    pinned: bool = False
    status: NoteStatus = "active"
    valid_from: str | None = None
    valid_until: str | None = None  # inclusive
    tags: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    origin: Origin | None = None
    applies_to: list[str] = Field(default_factory=list)
    code_refs: list[CodeRef] = Field(default_factory=list)
    relations: list[Relation] = Field(default_factory=list)
    inline_links: list[str] = Field(default_factory=list)
    votes: Votes = Field(default_factory=Votes)
    created_at: str | None = None
    updated_at: str | None = None
    verified_at: str | None = None
    occurred_at: str | None = None
    modified_at: str | None = Field(default=None, exclude=True)  # of the file
    author: str | None = None
    verified_by: str | None = None
    extra_frontmatter: dict[str, Any] = Field(default_factory=dict)
    body: str = ""
    raw: str = ""
    frontmatter_issues: list[FrontmatterIssue] = Field(default_factory=list)
    # Known keys whose value was not understood (e.g. scope: repo), written back verbatim
    preserved_frontmatter: dict[str, Any] = Field(default_factory=dict, exclude=True)

    @property
    def fatal_issue(self) -> FrontmatterIssue | None:
        return next((i for i in self.frontmatter_issues if i.fatal), None)

    @property
    def directory(self) -> str:
        if "/" not in self.path:
            return ""
        return self.path.rsplit("/", 1)[0]

    @property
    def stem(self) -> str:
        name = self.path.rsplit("/", 1)[-1]
        return name.removesuffix(".md")


class WorkspaceIdentity(BaseModel):
    """Normalized identity of an agent's active working directory."""

    cwd: str
    git_root: str | None = None
    repo: str | None = None
    root_commit: str | None = None
    project_name: str | None = None
    stack_hints: list[str] = Field(default_factory=list)


class SearchHit(BaseModel):
    """Ranked search result item."""

    path: str
    title: str
    summary: str = ""
    kind: str | None = None
    snippet: str = ""
    score: float
    scope: Scope = "global"
    scope_reason: str = "global"  # why the note is visible in this workspace
    retrieval_source: RetrievalSource = "match"
    linked_from: str | None = None  # the note that led here, unless this one matched itself
    contradicted_by: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    votes: Votes = Field(default_factory=Votes)
    needs_review: bool = False
    disputed: bool = False
    relation_count: int = 0
    origin_repo: str | None = None
    section_breadcrumb: str | None = None
    section_lines: tuple[int, int] | None = None
    superseded_by: str | None = None
    inactive: str | None = None  # why the note is not current, e.g. "archived"
    updated_at: str | None = None
    verified_at: str | None = None
    occurred_at: str | None = None
    stale: bool = False  # not verified for longer than the configured grace period
    team: bool = False  # from the .kovara/ folder of the repository, with a full path


class AdjacentEntry(BaseModel):
    """Compact summary of an adjacent knowledge document."""

    path: str
    title: str
    summary: str = ""
    scope: Scope = "global"
    votes: Votes = Field(default_factory=Votes)


class AdjacentResult(BaseModel):
    """Documents hierarchically adjacent to a target knowledge document."""

    path: str
    directory: str
    same_dir: list[AdjacentEntry] = Field(default_factory=list)
    parent_dir: list[AdjacentEntry] = Field(default_factory=list)
    child_dirs: list[AdjacentEntry] = Field(default_factory=list)


class RelationEdgeInfo(BaseModel):
    """Resolved directed relation edge for CLI/API output."""

    source: str
    target: str
    type: RelationType
    note: str | None = None
    origin_kind: Literal["frontmatter", "inline"] = "frontmatter"
    exists: bool = True
    target_title: str | None = None
    source_title: str | None = None
    hop: int = 1


class RelationsResult(BaseModel):
    """Outgoing, incoming, and multi-hop relations for a knowledge document."""

    path: str
    outgoing: list[RelationEdgeInfo] = Field(default_factory=list)
    incoming: list[RelationEdgeInfo] = Field(default_factory=list)
    extended: list[RelationEdgeInfo] = Field(default_factory=list)


class GraphNode(BaseModel):
    """Node in the unified hierarchy + relation knowledge graph."""

    id: str
    label: str
    kind: Literal["doc", "directory", "missing"]  # "missing" is linked but does not exist
    path: str
    directory: str = ""
    scope: Scope | None = None
    summary: str = ""
    tags: list[str] = Field(default_factory=list)
    votes: Votes | None = None
    needs_review: bool = False
    origin_repo: str | None = None
    degree: int = 0


class GraphEdge(BaseModel):
    """Edge in the unified hierarchy + relation knowledge graph."""

    source: str
    target: str
    kind: Literal["hierarchy", "relation", "sibling"]
    type: str = "related"
    note: str | None = None
    broken: bool = False


class GraphData(BaseModel):
    """Full or filtered graph payload."""

    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)


class TreeNode(BaseModel):
    """Recursive hierarchy tree representation."""

    name: str
    path: str
    kind: Literal["directory", "doc"]
    doc_count: int = 0
    title: str | None = None
    scope: Scope | None = None
    votes: Votes | None = None
    needs_review: bool = False
    children: list[TreeNode] = Field(default_factory=list)


class LintIssue(BaseModel):
    """Single health/maintenance finding produced by kovara lint."""

    code: str
    severity: LintSeverity
    path: str | None = None
    message: str
    suggestion: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
