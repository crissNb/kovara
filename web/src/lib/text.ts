/** Text handling without a browser, so that `npm test` can check it. */

const CODE = /(^(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^\2[`~]*[ \t]*$|$(?![\s\S]))|`[^`\n]+`)/gm;
const WIKILINK = /(?<!!)\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|([^\]]+))?\]\]/g;

export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** The note a link means: its path, or its file name if only one note has it. */
export function findNote<T extends { path: string }>(notes: T[], target: string): T | undefined {
  const path = target.trim().endsWith(".md") ? target.trim() : `${target.trim()}.md`;
  const exact = notes.find((note) => note.path === path);
  if (exact || path.includes("/")) return exact;
  const named = notes.filter((note) => note.path.split("/").pop() === path);
  return named.length === 1 ? named[0] : undefined;
}

function replaceOutsideCode(markdown: string, replace: (text: string) => string): string {
  let result = "";
  let end = 0;
  for (const match of markdown.matchAll(CODE)) {
    result += replace(markdown.slice(end, match.index)) + match[0];
    end = match.index + match[0].length;
  }
  return result + replace(markdown.slice(end));
}

/** Turn [[wikilinks]] into HTML links, marking those that lead nowhere. */
export function linkNotes(markdown: string, notes: { path: string }[]): string {
  return replaceOutsideCode(markdown, (text) =>
    text.replace(WIKILINK, (_match, target: string, label?: string) => {
      const found = findNote(notes, target);
      const path = found?.path ?? target.trim();
      const kind = found ? "wikilink" : "wikilink missing";
      return (
        `<a href="#note:${encodeURIComponent(path)}" class="${kind}" ` +
        `data-note="${encodeURIComponent(path)}">${escapeHtml((label ?? target).trim())}</a>`
      );
    })
  );
}

/** Path of the note a relative Markdown link leads to, seen from the note at `from`. */
export function notePathOf(href: string, from: string): string | null {
  const file = href.split("#")[0];
  if (/^[a-z][a-z0-9+.-]*:|^\//i.test(file) || !file.endsWith(".md")) return null;
  const parts = from.split("/").slice(0, -1);
  for (const part of decodeURIComponent(file).split("/")) {
    if (part === "..") {
      if (parts.pop() === undefined) return null;
    } else if (part !== "." && part !== "") {
      parts.push(part);
    }
  }
  return parts.join("/");
}

export interface TextPart {
  text: string;
  hit: boolean;
}

/** Split text into parts, marking the words and "phrases" of the search query. */
export function highlight(text: string, query: string): TextPart[] {
  const terms = [...query.matchAll(/(-?)"([^"]+)"|(-?)(\S+)/g)]
    .filter((match) => !match[1] && !match[3])
    .map((match) => (match[2] ?? match[4]).trim())
    .filter((term) => term.length > 1)
    .map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (terms.length === 0) return [{ text, hit: false }];
  return text
    .split(new RegExp(`(${terms.join("|")})`, "gi"))
    .map((part, i) => ({ text: part, hit: i % 2 === 1 }))
    .filter((part) => part.text !== "");
}
