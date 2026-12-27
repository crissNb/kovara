import assert from "node:assert/strict";
import { test } from "node:test";
import { findNote, highlight, linkNotes, notePathOf } from "../src/lib/text.ts";

const notes = ["db/wal.md", "db/locks.md", "ops/locks.md"].map((path) => ({ path }));

test("short links find a note only if the name is unique", () => {
  assert.equal(findNote(notes, "wal")?.path, "db/wal.md");
  assert.equal(findNote(notes, "db/wal.md")?.path, "db/wal.md");
  assert.equal(findNote(notes, "locks"), undefined);
  assert.equal(findNote(notes, "ops/locks")?.path, "ops/locks.md");
});

test("wikilinks cannot smuggle in HTML", () => {
  const html = linkNotes("Use [[db/wal|Map<T> & \"x\"]] or [[<img src=x onerror=alert(1)>]]", notes);
  assert.match(html, />Map&lt;T&gt; &amp; &quot;x&quot;<\/a>/);
  assert.doesNotMatch(html, /<img/);
});

test("links to missing notes are marked", () => {
  assert.match(linkNotes("[[wal]]", notes), /class="wikilink"/);
  assert.match(linkNotes("[[gone]]", notes), /class="wikilink missing"/);
});

test("code stays as it is", () => {
  const text = "`[[wal]]`\n\n```\n[[wal]]\n```\n\n~~~\n[[wal]]\n~~~\n\n![[wal]]";
  assert.equal(linkNotes(text, notes), text);
});

test("relative Markdown links lead to notes, other links do not", () => {
  assert.equal(notePathOf("./wal.md", "db/locks.md"), "db/wal.md");
  assert.equal(notePathOf("../ops/locks.md#why", "db/wal.md"), "ops/locks.md");
  assert.equal(notePathOf("../../x.md", "db/wal.md"), null);
  assert.equal(notePathOf("https://example.com/a.md", "db/wal.md"), null);
  assert.equal(notePathOf("#part", "db/wal.md"), null);
});

test("the words of the query are highlighted", () => {
  const marked = (text: string, query: string) =>
    highlight(text, query).filter((part) => part.hit).map((part) => part.text);
  assert.deepEqual(marked("Set busy_timeout in WAL mode", "wal timeout"), ["timeout", "WAL"]);
  assert.deepEqual(marked("a [link] (x+y)", '"x+y" -link a'), ["x+y"]);
  assert.deepEqual(highlight("plain", ""), [{ text: "plain", hit: false }]);
});
