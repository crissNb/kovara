import { useState } from "react";
import type { KnowledgeDoc, NoteKind, NoteProperties, NoteStatus, Scope } from "../types";

interface PropertiesFormProps {
  doc: KnowledgeDoc;
  onSave: (changes: NoteProperties) => Promise<void>;
  onClose: () => void;
}

export const KINDS: NoteKind[] = [
  "preference",
  "convention",
  "decision",
  "procedure",
  "pitfall",
  "reference",
];
const STATUSES: NoteStatus[] = ["active", "superseded", "retracted", "archived"];

export function splitList(text: string): string[] {
  return text
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);
}

/** Only what differs is sent, so an unrelated change made meanwhile is kept. */
function changesTo(doc: KnowledgeDoc, form: FormData): NoteProperties {
  const text = (name: string) => String(form.get(name) ?? "").trim();
  const wanted: Required<NoteProperties> = {
    title: text("title"),
    summary: text("summary"),
    kind: text("kind") as NoteKind | "",
    status: text("status") as NoteStatus,
    scope: text("scope") as Scope,
    applies_to: splitList(text("applies_to")),
    tags: splitList(text("tags")),
    aliases: splitList(text("aliases")),
    valid_from: text("valid_from"),
    valid_until: text("valid_until"),
    pinned: form.has("pinned"),
  };
  const current: Required<NoteProperties> = {
    title: doc.title,
    summary: doc.summary,
    kind: doc.kind ?? "",
    status: doc.status,
    scope: doc.scope,
    applies_to: doc.applies_to,
    tags: doc.tags,
    aliases: doc.aliases,
    valid_from: doc.valid_from?.slice(0, 10) ?? "",
    valid_until: doc.valid_until?.slice(0, 10) ?? "",
    pinned: Boolean(doc.pinned),
  };
  return Object.fromEntries(
    Object.entries(wanted).filter(
      ([name, value]) =>
        JSON.stringify(value) !== JSON.stringify(current[name as keyof NoteProperties])
    )
  );
}

export function PropertiesForm({ doc, onSave, onClose }: PropertiesFormProps) {
  const [saving, setSaving] = useState(false);
  const [scope, setScope] = useState<Scope>(doc.scope);

  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const changes = changesTo(doc, new FormData(e.currentTarget));
    if (Object.keys(changes).length === 0) {
      onClose();
      return;
    }
    setSaving(true);
    await onSave(changes);
    setSaving(false);
  };

  return (
    <form className="properties form-grid" onSubmit={(e) => void submit(e)}>
      <label className="field">
        <span>TITLE</span>
        <input name="title" type="text" required defaultValue={doc.title} />
      </label>
      <label className="field">
        <span>SUMMARY</span>
        <input name="summary" type="text" defaultValue={doc.summary} />
      </label>
      <div className="field-grid">
        <label className="field">
          <span>KIND</span>
          <select name="kind" defaultValue={doc.kind ?? ""}>
            <option value="">not set</option>
            {KINDS.map((kind) => (
              <option key={kind}>{kind}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>STATUS</span>
          <select name="status" defaultValue={doc.status}>
            {STATUSES.map((status) => (
              <option key={status}>{status}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>SCOPE</span>
          <select name="scope" value={scope} onChange={(e) => setScope(e.target.value as Scope)}>
            <option>global</option>
            <option>project</option>
          </select>
        </label>
        <label className="field">
          <span>VALID FROM</span>
          <input name="valid_from" type="date" defaultValue={doc.valid_from?.slice(0, 10) ?? ""} />
        </label>
        <label className="field">
          <span>VALID UNTIL</span>
          <input name="valid_until" type="date" defaultValue={doc.valid_until?.slice(0, 10) ?? ""} />
        </label>
        <label className="field check">
          <input name="pinned" type="checkbox" defaultChecked={Boolean(doc.pinned)} />
          <span>PINNED</span>
        </label>
      </div>
      <label className="field" hidden={scope !== "project"}>
        <span>REPOSITORIES (HOST/OWNER/REPO, COMMA-SEPARATED)</span>
        <input name="applies_to" type="text" defaultValue={doc.applies_to.join(", ")} />
      </label>
      <label className="field">
        <span>TAGS (COMMA-SEPARATED)</span>
        <input name="tags" type="text" defaultValue={doc.tags.join(", ")} />
      </label>
      <label className="field">
        <span>OTHER NAMES (COMMA-SEPARATED)</span>
        <input name="aliases" type="text" defaultValue={doc.aliases.join(", ")} />
      </label>
      <div className="form-actions">
        <button type="button" className="btn" onClick={onClose}>
          CANCEL
        </button>
        <button type="submit" className="btn btn-primary" disabled={saving}>
          {saving ? "SAVING..." : "SAVE PROPERTIES"}
        </button>
      </div>
    </form>
  );
}
