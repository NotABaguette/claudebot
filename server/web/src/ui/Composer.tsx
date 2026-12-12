import { ArrowUp, FileText, Paperclip, Square, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { DropHint, insertIntoField, useDropZone } from "./drop.tsx";
import { MAX_ATTACHMENTS, MAX_IMAGE_B64, classifyFile } from "./dropcore.ts";
import { fileToBase64, shrinkImage, toast } from "./kit.tsx";

export interface OutgoingAttachment {
  kind: "image" | "pdf" | "text";
  mediaType: string;
  name: string;
  data: string;
}

const coarse = typeof matchMedia !== "undefined" && matchMedia("(pointer: coarse)").matches;

/** A file picked, pasted or dropped, as the attachment the chat sends (limits in dropcore.ts). */
async function toAttachment(f: File): Promise<OutgoingAttachment> {
  const k = classifyFile(f);
  if (k.kind === "refused") throw new Error(k.reason);
  if (k.kind === "image") {
    const s = await shrinkImage(f);
    if (s.data.length > MAX_IMAGE_B64) throw new Error(`${f.name} is too large`);
    return { kind: "image", mediaType: s.mediaType, name: f.name, data: s.data };
  }
  if (k.kind === "pdf") return { kind: "pdf", mediaType: "application/pdf", name: f.name, data: await fileToBase64(f) };
  const text = await f.text();
  if (text.includes("\u0000")) throw new Error(`${f.name} isn't a text file`);
  return { kind: "text", mediaType: "text/plain", name: f.name, data: btoa(unescape(encodeURIComponent(text))) };
}

export function Composer({ onSend, onStop, running, disabled, placeholder, draftKey }: { onSend: (text: string, files: OutgoingAttachment[]) => void; onStop?: () => void; running?: boolean; disabled?: boolean; placeholder?: string; draftKey?: string }) {
  const [text, setText] = useState(() => (draftKey ? sessionStorage.getItem(draftKey) ?? "" : ""));
  const [files, setFiles] = useState<OutgoingAttachment[]>([]);
  const ta = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (draftKey) sessionStorage.setItem(draftKey, text);
  }, [text, draftKey]);
  useEffect(() => {
    const el = ta.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, window.innerHeight * 0.4)}px`;
  }, [text]);
  useEffect(() => {
    if (!running || !onStop) return;
    const k = (e: KeyboardEvent) => e.key === "Escape" && onStop();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [running, onStop]);

  const send = () => {
    const t = text.trim();
    if ((!t && !files.length) || disabled) return;
    onSend(t, files);
    setText("");
    setFiles([]);
    if (!coarse) ta.current?.focus();
  };
  const add = async (list: FileList | File[]) => {
    for (const f of Array.from(list)) {
      try {
        const a = await toAttachment(f);
        setFiles((cur) => (cur.length >= MAX_ATTACHMENTS ? (toast(`At most ${MAX_ATTACHMENTS} attachments`), cur) : [...cur, a]));
      } catch (e) {
        toast((e as Error).message);
      }
    }
  };
  // files dropped become attachments (as if picked); dropped text or a link goes into the message at the caret
  const drop = useDropZone(
    ({ files: dropped, text: t }) => {
      if (dropped.length) void add(dropped);
      else if (t) insertIntoField(ta.current, text, setText, t);
    },
    { disabled },
  );

  return (
    <div className="composer">
      {running && <div className="hint">A reply is in progress. What you send now waits its turn.{coarse ? "" : " Esc stops it."}</div>}
      <div className={`composer-box${drop.active ? " drop-on" : ""}`} {...drop.props} data-testid="composer-drop">
        <DropHint active={drop.active} label="Drop images, PDFs, text files or links" />
        {!!files.length && (
          <div className="files">
            {files.map((f, i) => (
              <span key={i}>
                <FileText style={{ width: 14, height: 14 }} /> {f.name}
                <button className="icon sm" style={{ width: 22, height: 22 }} onClick={() => setFiles(files.filter((_, j) => j !== i))} aria-label={`Remove ${f.name}`}>
                  <X />
                </button>
              </span>
            ))}
          </div>
        )}
        <div className="composer-row">
          <button className="icon" onClick={() => fileInput.current?.click()} aria-label="Attach files" title="Attach images, PDFs or text files">
            <Paperclip />
          </button>
          <input ref={fileInput} type="file" multiple hidden accept="image/*,application/pdf,text/*,.md,.json,.csv,.ts,.js,.py,.go,.rs,.swift,.yaml,.yml,.toml,.sh,.sql,.html,.css" onChange={(e) => (e.target.files && add(e.target.files), (e.target.value = ""))} />
          <textarea
            ref={ta}
            rows={1}
            value={text}
            placeholder={placeholder ?? "Message"}
            onChange={(e) => setText(e.target.value)}
            onPaste={(e) => {
              const fs = Array.from(e.clipboardData.files);
              if (fs.length) {
                e.preventDefault();
                void add(fs);
              }
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !coarse && !e.nativeEvent.isComposing) {
                e.preventDefault();
                send();
              }
            }}
            enterKeyHint="send"
            aria-label="Message"
          />
          {running && !text.trim() && !files.length && onStop ? (
            <button className="send stop" onClick={onStop} aria-label="Stop" title="Stop">
              <Square style={{ width: 14, height: 14, fill: "currentColor" }} />
            </button>
          ) : (
            <button className="send" onClick={send} disabled={disabled || (!text.trim() && !files.length)} aria-label="Send">
              <ArrowUp />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
