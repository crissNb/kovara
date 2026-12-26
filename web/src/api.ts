import type {
  DocDetailPayload,
  DocListItem,
  GraphData,
  KnowledgeDoc,
  LintIssue,
  RelationType,
  Scope,
  SearchHit,
  TreeNode,
  VaultInfo,
  VoteEvent,
  Votes,
} from "./types";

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
    throw new Error(detail);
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
    tags: string[];
    body: string;
  }) =>
    request<KnowledgeDoc>("/api/doc", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  saveRawDoc: (path: string, raw: string) =>
    request<KnowledgeDoc>("/api/doc", {
      method: "PUT",
      body: JSON.stringify({ path, raw }),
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

  search: (q: string, scope?: Scope) => {
    const params = new URLSearchParams({ q, limit: "25", all_projects: "true" });
    if (scope) params.set("scope", scope);
    return request<SearchHit[]>(`/api/search?${params.toString()}`);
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
