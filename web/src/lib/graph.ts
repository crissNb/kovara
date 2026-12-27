import type { GraphData, GraphNode, GraphOptions } from "../types";

function isVisible(node: GraphNode, { hierarchy, flatten, scope, directory }: GraphOptions) {
  if (node.kind === "directory") return hierarchy && !flatten && !scope && !directory;
  if (node.kind === "missing") return true;
  return (
    (!scope || node.scope === scope) &&
    (!directory || node.directory === directory || node.directory.startsWith(`${directory}/`))
  );
}

/** What /api/graph returns for these options, taken from the graph of everything. */
export function selectGraph(data: GraphData, options: GraphOptions): GraphData {
  const visible = new Set(data.nodes.filter((n) => isVisible(n, options)).map((n) => n.id));
  const edges = data.edges.filter(
    (e) =>
      visible.has(e.source) &&
      visible.has(e.target) &&
      (e.kind !== "relation" || options.relations)
  );
  const degree = new Map<string, number>();
  for (const id of edges.flatMap((e) => [e.source, e.target])) {
    degree.set(id, (degree.get(id) ?? 0) + 1);
  }
  const nodes = data.nodes
    .filter((n) => visible.has(n.id) && (n.kind !== "missing" || degree.has(n.id)))
    .map((n) => ({ ...n, degree: degree.get(n.id) ?? 0 }));
  return { nodes, edges };
}

/** Warnings and body out of read_kb's answer, which also has the YAML and a footer for agents. */
export function noteBody(answer: string): string {
  const footer = answer.lastIndexOf("\n---\nkovara: path=");
  const text = footer < 0 ? answer : answer.slice(0, footer).trimEnd();
  return text.replace(/(^|\n)---\n(?:[\w-]+:.*\n|[ \t-].*\n)+---\n\n?/, "$1");
}
