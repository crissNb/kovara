import type {
  DocDetailPayload,
  DocListItem,
  GraphData,
  KnowledgeDoc,
  LintIssue,
  NoteProperties,
  NoteVersion,
  RelationType,
  Scope,
  SearchFilters,
  SearchHit,
  TreeNode,
  VaultInfo,
  VoteEvent,
  Votes,
} from "./types";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number
  ) {
    super(message);
  }
}

/** A restarted server has a new session, which loading the page again joins; but not in a loop. */
function joinNewSession() {
  const last = Number(window.sessionStorage.getItem("kovara-reload") ?? 0);
  if (Date.now() - last > 10_000) {
    window.sessionStorage.setItem("kovara-reload", String(Date.now()));
    window.location.reload();
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const err = (await res.json()) as { detail?: string };
      if (err.detail) detail = err.detail;
    } catch {
      // keep status text
    }
    if (res.status === 401) joinNewSession();
    throw new ApiError(detail, res.status);
  }
  return (await res.json()) as T;
}

export const api = {
  getInfo: () => request<VaultInfo>("/api/info"),

  getTree: (directory = "") =>
    request<TreeNode>(`/api/tree?directory=${encodeURIComponent(directory)}`),

  listDocs: (scope?: Scope) =>
    request<DocListItem[]>(
      scope ? `/api/docs?scope=${encodeURIComponent(scope)}` : "/api/docs"
    ),

  getDoc: (path: string) =>
    request<DocDetailPayload>(`/api/doc?path=${encodeURIComponent(path)}`),

  createDoc: (payload: {
    path: string;
    title: string;
    summary: string;
    scope: Scope;
    applies_to: string[];
    tags: string[];
    body: string;
  }) =>
    request<KnowledgeDoc>("/api/doc", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  /** Fails with status 409 if the note no longer has the content hash that was edited. */
  saveRawDoc: (path: string, raw: string, expected_hash?: string) =>
    request<KnowledgeDoc>("/api/doc", {
      method: "PUT",
      body: JSON.stringify({ path, raw, expected_hash }),
    }),

  updateProperties: (path: string, changes: NoteProperties, expected_hash?: string) =>
    request<KnowledgeDoc>("/api/doc", {
      method: "PUT",
      body: JSON.stringify({ path, ...changes, expected_hash }),
    }),

  supersede: (newer: string, old: string) =>
    request<KnowledgeDoc>("/api/doc/supersede", {
      method: "POST",
      body: JSON.stringify({ new: newer, old }),
    }),

  resolve: (path: string, reason?: string) =>
    request<{ path: string }>("/api/resolve", {
      method: "POST",
      body: JSON.stringify({ path, reason: reason?.trim() || null }),
    }),

  pruneFolders: () => request<{ removed: string[] }>("/api/prune", { method: "POST" }),

  getHistory: (path: string) =>
    request<NoteVersion[]>(`/api/git/history?path=${encodeURIComponent(path)}`),

  previewRestore: (path: string, rev: string) =>
    request<{ diff: string }>(`/api/git/preview?${new URLSearchParams({ path, rev })}`),

  restore: (path: string, rev: string) =>
    request<{ doc: KnowledgeDoc }>("/api/git/restore", {
      method: "POST",
      body: JSON.stringify({ path, rev }),
    }),

  moveDoc: (src: string, dst: string) =>
    request<{ doc: KnowledgeDoc; rewritten_backlinks: string[] }>("/api/doc/move", {
      method: "POST",
      body: JSON.stringify({ src, dst }),
    }),

  deleteDoc: (path: string) =>
    request<{ deleted: string }>(`/api/doc?path=${encodeURIComponent(path)}`, {
      method: "DELETE",
    }),

  addLink: (src: string, target: string, type: RelationType, note?: string) =>
    request<{ doc: KnowledgeDoc }>("/api/doc/link", {
      method: "POST",
      body: JSON.stringify({ src, target, type, note: note || null }),
    }),

  removeLink: (src: string, target: string, type?: string) =>
    request<{ doc: KnowledgeDoc }>("/api/doc/unlink", {
      method: "POST",
      body: JSON.stringify({ src, target, type: type || null }),
    }),

  vote: (path: string, direction: "up" | "down", reason?: string) =>
    request<{
      path: string;
      votes: Votes;
      needs_review: boolean;
      votes_history: VoteEvent[];
    }>("/api/vote", {
      method: "POST",
      body: JSON.stringify({
        path,
        direction,
        reason: reason?.trim() || null,
        by: "human",
      }),
    }),

  search: (q: string, filters: SearchFilters, signal?: AbortSignal) => {
    const params = new URLSearchParams({ q, limit: "25", all_projects: "true" });
    for (const [name, value] of Object.entries(filters)) {
      if (value) params.set(name, value);
    }
    return request<SearchHit[]>(`/api/search?${params.toString()}`, { signal });
  },

  getGraph: (opts: {
    flatten: boolean;
    hierarchy: boolean;
    relations: boolean;
    scope?: Scope | "";
    directory?: string;
  }) => {
    const params = new URLSearchParams({
      flatten: String(opts.flatten),
      hierarchy: String(opts.hierarchy),
      relations: String(opts.relations),
    });
    if (opts.scope) params.set("scope", opts.scope);
    if (opts.directory) params.set("directory", opts.directory);
    return request<GraphData>(`/api/graph?${params.toString()}`);
  },

  getLint: () => request<LintIssue[]>("/api/lint"),
};
