import { useId, useMemo, useRef, useState } from "react";
import type { DocListItem } from "../types";

interface NoteComboboxProps {
  notes: DocListItem[];
  value: string;
  onChange: (path: string) => void;
}

const MAX_OPTIONS = 12;

function matching(notes: DocListItem[], typed: string): DocListItem[] {
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
  return notes
    .filter((note) => {
      const text = `${note.path} ${note.title}`.toLowerCase();
      return words.every((word) => text.includes(word));
    })
    .slice(0, MAX_OPTIONS);
}

/** Find a note by typing part of its title or path.
 *  https://www.w3.org/WAI/ARIA/apg/patterns/combobox/examples/combobox-autocomplete-list/ */
export function NoteCombobox({ notes, value, onChange }: NoteComboboxProps) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const listId = useId();
  const list = useRef<HTMLUListElement | null>(null);
  const options = useMemo(() => matching(notes, value), [notes, value]);

  const choose = (path: string) => {
    onChange(path);
    setOpen(false);
    setActive(-1);
  };

  const move = (step: number) => {
    if (options.length === 0) return;
    const next = open ? (active + step + options.length) % options.length : 0;
    setOpen(true);
    setActive(next);
    list.current?.children[next]?.scrollIntoView({ block: "nearest" });
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      move(e.key === "ArrowDown" ? 1 : -1);
    } else if (e.key === "Enter" && open && options[active]) {
      e.preventDefault();
      choose(options[active].path);
    } else if (e.key === "Escape" && open) {
      e.stopPropagation();
      setOpen(false);
      setActive(-1);
    }
  };

  return (
    <div className="combobox">
      <input
        type="text"
        role="combobox"
        aria-label="Target note"
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={listId}
        aria-activedescendant={open && active >= 0 ? `${listId}-${active}` : undefined}
        placeholder="Find target note..."
        autoComplete="off"
        required
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setActive(-1);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
      />
      <ul id={listId} ref={list} role="listbox" aria-label="Notes" hidden={!open || !options.length}>
        {options.map((note, i) => (
          <li
            key={note.path}
            id={`${listId}-${i}`}
            role="option"
            aria-selected={i === active}
            className={i === active ? "active" : ""}
            // Before the input loses focus, which closes the list
            onMouseDown={(e) => {
              e.preventDefault();
              choose(note.path);
            }}
          >
            <span className="ledger-title">{note.title}</span>
            <span className="ledger-sub">{note.path}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
