import DOMPurify from "dompurify";
import { Marked } from "marked";
import { escapeHtml, linkNotes } from "./text";

const markdown = new Marked({
  gfm: true,
  renderer: {
    // Loading a picture tells its server that the note was opened, so only link to it.
    // Pictures written as HTML are left out below.
    image({ href, title, text }) {
      const label = escapeHtml(text || title || href);
      return `<a href="${escapeHtml(href)}">[image: ${label}]</a>`;
    },
  },
});

DOMPurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A" && /^https?:/i.test(node.getAttribute("href") ?? "")) {
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer");
  }
});

export function renderMarkdown(text: string, notes: { path: string }[]): string {
  const html = markdown.parse(linkNotes(text, notes), { async: false });
  return DOMPurify.sanitize(html, {
    FORBID_ATTR: ["style"],
    FORBID_TAGS: ["style", "form", "button", "textarea", "select", "img", "picture", "audio", "video"],
  });
}
