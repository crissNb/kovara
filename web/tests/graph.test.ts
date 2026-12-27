import assert from "node:assert/strict";
import { test } from "node:test";
import { selectGraph, noteBody } from "../src/lib/graph.ts";

const node = (id: string, kind = "doc", directory = "", scope = "global") => ({
  id, kind, directory, scope, label: id, path: id, degree: 9,
});
const data = {
  nodes: [
    node("dir:db", "directory"),
    node("db/wal.md", "doc", "db"),
    node("db/deep/x.md", "doc", "db/deep"),
    node("ops/a.md", "doc", "ops", "project"),
    node("gone.md", "missing"),
  ],
  edges: [
    { source: "dir:db", target: "db/wal.md", kind: "hierarchy", type: "contains" },
    { source: "db/wal.md", target: "ops/a.md", kind: "relation", type: "related" },
    { source: "db/wal.md", target: "gone.md", kind: "relation", type: "wikilink", broken: true },
  ],
} as never;
const all = { flatten: false, hierarchy: true, relations: true };
const ids = (options: object) => selectGraph(data, { ...all, ...options }).nodes.map((n) => n.id);

test("everything stays without filters", () => {
  assert.equal(ids({}).length, 5);
});

test("a flat graph has no folders", () => {
  const flat = selectGraph(data, { ...all, flatten: true, hierarchy: false });
  assert.ok(flat.nodes.every((n) => n.kind !== "directory"));
  assert.deepEqual(flat.edges.map((e) => e.kind), ["relation", "relation"]);
  assert.equal(flat.nodes.find((n) => n.id === "db/wal.md")?.degree, 2);
});

test("missing notes go with their links", () => {
  assert.deepEqual(ids({ relations: false }), ["dir:db", "db/wal.md", "db/deep/x.md", "ops/a.md"]);
  assert.ok(!ids({ scope: "project" }).includes("gone.md"));
});

test("scope and folder choose notes, and links need both ends", () => {
  assert.deepEqual(ids({ scope: "project" }), ["ops/a.md"]);
  assert.deepEqual(ids({ directory: "db", flatten: true }), ["db/wal.md", "db/deep/x.md", "gone.md"]);
  assert.equal(selectGraph(data, { ...all, directory: "ops" }).edges.length, 0);
});

test("neither the frontmatter nor the footer is shown, warnings are", () => {
  const text = "> [!WARNING]\n> Old\n\n---\ntitle: X\n---\n\n# X\n\n---\n\nEnd";
  assert.equal(noteBody(text), "> [!WARNING]\n> Old\n\n# X\n\n---\n\nEnd");
  assert.equal(noteBody("---\ntitle: X\n---\nBody"), "Body");
  assert.equal(noteBody("Body\n\n---\nkovara: path=a.md | votes=0\nadjacent: b.md"), "Body");
  assert.equal(noteBody("No frontmatter\n\n---\n\nEnd"), "No frontmatter\n\n---\n\nEnd");
});
