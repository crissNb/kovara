import { useCallback, useEffect, useMemo, useState } from "react";
import { useApp, type App, type McpUiHostContext } from "@modelcontextprotocol/ext-apps/react";
import { GraphView } from "../components/GraphView";
import { selectGraph, noteBody } from "../lib/graph";
import { renderMarkdown } from "../lib/markdown";
import { findNote, notePathOf } from "../lib/text";
import type { GraphData, GraphOptions } from "../types";

interface OpenNote {
  path: string;
  text: string;
}

const INFO = { name: "kovara-graph", version: "1.0.0" };
const CAPABILITIES = { availableDisplayModes: ["inline", "fullscreen"] as ("inline" | "fullscreen")[] };

/** Fill a fixed container; otherwise ask for a useful height within the limit. */
function heightFor(context: McpUiHostContext | undefined): string {
  const size = context?.containerDimensions;
  if (context?.displayMode === "fullscreen" || (size && "height" in size)) return "100vh";
  const limit = size && "maxHeight" in size ? size.maxHeight : undefined;
  return `${Math.min(560, limit ?? 560)}px`;
}

function textOf(result: Awaited<ReturnType<App["callServerTool"]>>): string {
  return result.content.map((part) => (part.type === "text" ? part.text : "")).join("\n");
}

export function GraphApp() {
  const [graph, setGraph] = useState<GraphData | null>(null);
  const [message, setMessage] = useState("LOADING GRAPH...");
  const [context, setContext] = useState<McpUiHostContext>();
  const [note, setNote] = useState<OpenNote | null>(null);

  const { app, error } = useApp({
    appInfo: INFO,
    capabilities: CAPABILITIES,
    onAppCreated: (created) => {
      created.ontoolresult = (result) => {
        if (result.structuredContent) setGraph(result.structuredContent as unknown as GraphData);
        else setMessage(textOf(result as Awaited<ReturnType<App["callServerTool"]>>));
      };
      created.onhostcontextchanged = (changed) => setContext((old) => ({ ...old, ...changed }));
    },
  });

  useEffect(() => {
    if (app) setContext((old) => ({ ...app.getHostContext(), ...old }));
  }, [app]);

  const theme = context?.theme ?? "light";
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.setProperty("--app-height", heightFor(context));
  }, [context, theme]);

  const load = useCallback(
    async (options: GraphOptions) => selectGraph(graph ?? { nodes: [], edges: [] }, options),
    [graph]
  );
  const notes = useMemo(() => graph?.nodes.filter((n) => n.kind === "doc") ?? [], [graph]);

  const open = useCallback(
    async (path: string) => {
      if (!app) return;
      setNote({ path, text: "Loading..." });
      try {
        const result = await app.callServerTool({
          name: "read_kb",
          arguments: { path, full: true },
        });
        setNote({ path, text: noteBody(textOf(result)) });
      } catch (err) {
        const reason = err instanceof Error ? err.message : String(err);
        setNote({ path, text: `This client did not let the page read the note: ${reason}` });
      }
    },
    [app]
  );

  const onLink = (e: React.MouseEvent) => {
    const anchor = (e.target as HTMLElement).closest("a");
    if (!anchor || !note) return;
    e.preventDefault(); // the page has nowhere to go
    const href = anchor.getAttribute("href") ?? "";
    const marked = anchor.getAttribute("data-note");
    const path = marked ? decodeURIComponent(marked) : notePathOf(href, note.path);
    const target = path && findNote(notes, path);
    if (target) void open(target.path);
    else if (/^https?:/.test(href)) void app?.openLink({ url: href });
  };

  if (error) return <div className="app-message">{error.message}</div>;
  if (!graph) return <div className="app-message">{message}</div>;
  return (
    <div className="app-shell">
      <GraphView theme={theme} revision={0} load={load} onOpenDoc={(path) => void open(path)} />
      {note && (
        <div className="app-note" role="dialog" aria-label={note.path}>
          <div className="app-note-bar">
            <button type="button" className="btn" autoFocus onClick={() => setNote(null)}>
              ← GRAPH
            </button>
            <span className="mono muted">{note.path}</span>
          </div>
          <div
            className="markdown-body"
            onClick={onLink}
            dangerouslySetInnerHTML={{ __html: renderMarkdown(note.text, notes) }}
          />
        </div>
      )}
    </div>
  );
}
