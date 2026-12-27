export type Scope = "global" | "project";

export type RelationType =
  | "related"
  | "depends_on"
  | "supersedes"
  | "contradicts"
  | "part_of"
  | "wikilink";

export type NoteKind =
  | "preference"
  | "convention"
  | "decision"
  | "procedure"
  | "pitfall"
  | "reference";

export type NoteStatus = "active" | "superseded" | "retracted" | "archived";

export interface Votes {
  up: number;
  down: number;
}

export interface Origin {
  repo?: string | null;
  root_commit?: string | null;
  path?: string | null;
  captured_at?: string | null;
}

export interface Relation {
  target: string;
  type: RelationType;
  note?: string | null;
  source: "frontmatter" | "inline";
}

export interface KnowledgeDoc {
  path: string;
  title: string;
  summary: string;
  scope: Scope;
  kind?: NoteKind | null;
  status: NoteStatus;
  valid_from?: string | null;
  valid_until?: string | null;
  aliases: string[];
  pinned?: boolean;
  tags: string[];
  origin?: Origin | null;
  applies_to: string[];
  relations: Relation[];
  inline_links: string[];
  votes: Votes;
  created_at?: string | null;
  updated_at?: string | null;
  verified_at?: string | null;
  body: string;
  raw: string;
}

export interface DocListItem {
  path: string;
  title: string;
  summary: string;
  scope: Scope;
  pinned?: boolean;
  tags: string[];
  votes: Votes;
  needs_review: boolean;
  origin_repo?: string | null;
  updated_at?: string | null;
  verified_at?: string | null;
}

export interface TreeNode {
  name: string;
  path: string;
  kind: "directory" | "doc";
  doc_count: number;
  title?: string | null;
  scope?: Scope | null;
  votes?: Votes | null;
  needs_review: boolean;
  children: TreeNode[];
}

export interface AdjacentEntry {
  path: string;
  title: string;
  summary: string;
  scope: Scope;
  votes: Votes;
}

export interface AdjacentResult {
  path: string;
  directory: string;
  same_dir: AdjacentEntry[];
  parent_dir: AdjacentEntry[];
  child_dirs: AdjacentEntry[];
}

export interface RelationEdgeInfo {
  source: string;
  target: string;
  type: RelationType;
  note?: string | null;
  origin_kind: "frontmatter" | "inline";
  exists: boolean;
  target_title?: string | null;
  source_title?: string | null;
  hop: number;
}

export interface RelationsResult {
  path: string;
  outgoing: RelationEdgeInfo[];
  incoming: RelationEdgeInfo[];
  extended: RelationEdgeInfo[];
}

export interface VoteEvent {
  timestamp: string;
  path: string;
  direction: "up" | "down" | "resolve";
  reason?: string | null;
  by: string;
  origin_repo?: string | null;
}

/** A reason to double-check a note, and the other notes it is about. */
export interface Concern {
  kind:
    | "team"
    | "frontmatter"
    | "superseded"
    | "inactive"
    | "dependency"
    | "code"
    | "contradicts"
    | "needs_review"
    | "disputed";
  text: string;
  targets: string[];
}

export interface NoteProperties {
  title?: string;
  summary?: string;
  scope?: Scope;
  applies_to?: string[];
  kind?: NoteKind | "";
  status?: NoteStatus;
  pinned?: boolean;
  tags?: string[];
  aliases?: string[];
  valid_from?: string;
  valid_until?: string;
}

export interface NoteVersion {
  sha: string;
  short_sha: string;
  date: string;
  subject: string;
}

export interface SearchFilters {
  scope?: Scope | "";
  kind?: NoteKind | "";
  directory?: string;
  tag?: string;
  mode?: "auto" | "fts" | "hybrid";
}

export interface DocDetailPayload {
  doc: KnowledgeDoc;
  content_hash: string;
  concerns: Concern[];
  adjacent: AdjacentResult;
  relations: RelationsResult;
  votes_history: VoteEvent[];
}

export interface SearchHit {
  path: string;
  title: string;
  summary: string;
  snippet: string;
  score: number;
  scope: Scope;
  scope_reason: string;
  retrieval_source: 'match' | 'linked' | 'replacement';
  linked_from: string | null;
  contradicted_by: string[];
  tags: string[];
  votes: Votes;
  needs_review: boolean;
  disputed?: boolean;
  relation_count: number;
  origin_repo?: string | null;
  section_breadcrumb?: string | null;
  section_lines?: [number, number] | null;
  superseded_by?: string | null;
  inactive?: string | null;
}

export interface GraphNode {
  id: string;
  label: string;
  kind: "doc" | "directory" | "missing";
  path: string;
  directory: string;
  scope?: Scope | null;
  summary: string;
  tags: string[];
  votes?: Votes | null;
  needs_review: boolean;
  origin_repo?: string | null;
  degree: number;
}

export interface GraphEdge {
  source: string;
  target: string;
  kind: "hierarchy" | "relation" | "sibling";
  type: string;
  note?: string | null;
  broken: boolean;
}

export interface GraphOptions {
  flatten: boolean;
  hierarchy: boolean;
  relations: boolean;
  scope?: Scope | "";
  directory?: string;
}

export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface LintIssue {
  code: string;
  severity: "error" | "warning" | "info";
  path?: string | null;
  message: string;
  suggestion?: string | null;
  details: Record<string, unknown>;
}

export interface VaultInfo {
  version: string;
  home: string;
  vault_dir: string;
  doc_count: number;
  dir_count: number;
  needs_review_count: number;
  git_enabled: boolean;
  embeddings: {
    provider: string;
    model: string;
  };
  workspace: {
    cwd: string;
    git_root?: string | null;
    repo?: string | null;
    project_name?: string | null;
    stack_hints: string[];
  };
}
