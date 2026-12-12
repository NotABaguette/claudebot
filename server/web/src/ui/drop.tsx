import { type DragEvent, type RefObject, type TextareaHTMLAttributes, useRef, useState } from "react";
import { acceptsDrag, droppedText, insertAt, textOnlyRefusal } from "./dropcore.ts";
import { toast } from "./kit.tsx";

export interface Dropped {
  files: File[];
  text: string;
}

/**
 * Makes an element a drop target for files, text and links. `active` is true while something droppable is over
 * it (for the highlight). Nested children don't make it flicker: enters and leaves are counted.
 */
export function useDropZone(onDrop: (d: Dropped) => void, opts: { disabled?: boolean } = {}) {
  const [active, setActive] = useState(false);
  const depth = useRef(0);
  const ok = (e: DragEvent) => !opts.disabled && acceptsDrag(Array.from(e.dataTransfer?.types ?? []));
  const props = {
    onDragEnter: (e: DragEvent) => {
      if (!ok(e)) return;
      e.preventDefault();
      depth.current += 1;
      setActive(true);
    },
    onDragOver: (e: DragEvent) => {
      if (!ok(e)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "copy";
    },
    onDragLeave: (e: DragEvent) => {
      if (!ok(e)) return;
      depth.current = Math.max(0, depth.current - 1);
      if (!depth.current) setActive(false);
    },
    onDrop: (e: DragEvent) => {
      depth.current = 0;
      setActive(false);
      if (!ok(e)) return;
      e.preventDefault();
      const files = Array.from(e.dataTransfer.files ?? []);
      const text = files.length ? "" : droppedText(e.dataTransfer.getData("text/uri-list"), e.dataTransfer.getData("text/plain"));
      if (files.length || text) onDrop({ files, text });
    },
  };
  return { active, props };
}

/** Put `insert` into a textarea or input at its caret, through the setter that owns its value. */
export function insertIntoField(el: HTMLTextAreaElement | HTMLInputElement | null, value: string, set: (v: string) => void, insert: string) {
  const start = el?.selectionStart ?? value.length;
  const end = el?.selectionEnd ?? value.length;
  const next = insertAt(value, start, end, insert);
  set(next.value);
  requestAnimationFrame(() => {
    if (!el) return;
    el.focus();
    el.setSelectionRange(next.caret, next.caret);
  });
}

/**
 * A text-only box (a brief, a task, a reply to a run) as a drop target: dropped text and links go in at the
 * caret, dropped text files go in as their content, anything else is refused with the reason.
 */
export function useTextDrop<T extends HTMLTextAreaElement | HTMLInputElement>(ref: RefObject<T | null>, value: string, set: (v: string) => void, opts: { disabled?: boolean; maxLength?: number } = {}) {
  return useDropZone(
    async ({ files, text }) => {
      let add = text;
      for (const f of files) {
        const why = textOnlyRefusal(f);
        if (why) {
          toast(why);
          continue;
        }
        const content = await f.text();
        if (content.includes("\u0000")) {
          toast(`${f.name} isn't a text file`);
          continue;
        }
        add += (add ? "\n\n" : "") + content;
      }
      if (!add) return;
      if (opts.maxLength && value.length + add.length > opts.maxLength) {
        toast(`That's too long for this box (at most ${opts.maxLength.toLocaleString()} characters)`);
        return;
      }
      insertIntoField(ref.current, value, set, add);
    },
    { disabled: opts.disabled },
  );
}

/** A text box that takes drops (useTextDrop), for the composers that send text only. */
export function DropTextarea({ value, onChange, maxLength, disabled, ...rest }: Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "value" | "onChange"> & { value: string; onChange: (v: string) => void }) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const drop = useTextDrop(ref, value, onChange, { disabled, maxLength });
  return (
    <div className={`drop-zone${drop.active ? " drop-on" : ""}`} {...drop.props}>
      <DropHint active={drop.active} label="Drop text, a link or a text file" />
      <textarea ref={ref} value={value} onChange={(e) => onChange(e.target.value)} maxLength={maxLength} disabled={disabled} {...rest} />
    </div>
  );
}

/** The highlight shown over a drop target while something is dragged over it. */
export function DropHint({ active, label }: { active: boolean; label: string }) {
  if (!active) return null;
  return (
    <div className="drop-hint" aria-hidden="true">
      <span>{label}</span>
    </div>
  );
}
