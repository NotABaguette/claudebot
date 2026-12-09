import { ChevronLeft, X } from "lucide-react";
import { useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { Link } from "wouter";

// ---------- toast ----------
let toastMsg: { text: string; id: number } | null = null;
const toastSubs = new Set<() => void>();
export function toast(text: string) {
  const id = Date.now();
  toastMsg = { text, id };
  toastSubs.forEach((f) => f());
  setTimeout(() => {
    if (toastMsg?.id === id) {
      toastMsg = null;
      toastSubs.forEach((f) => f());
    }
  }, 3500);
}
export const toastError = (e: unknown) => toast((e as Error)?.message ?? String(e));
export function Toaster() {
  const m = useSyncExternalStore(
    (f) => (toastSubs.add(f), () => toastSubs.delete(f)),
    () => toastMsg,
  );
  return m ? (
    <div className="toast" role="status">
      {m.text}
    </div>
  ) : null;
}

// ---------- layout ----------
export function Bar({ title, sub, back, lead, children }: { title: ReactNode; sub?: ReactNode; back?: string; lead?: ReactNode; children?: ReactNode }) {
  return (
    <header className="bar">
      {back && (
        <Link href={back} className="icon narrow-only" aria-label="Back">
          <ChevronLeft />
        </Link>
      )}
      <div className="title">
        {lead}
        <div style={{ display: "grid", minWidth: 0 }}>
          <h1>{title}</h1>
          {sub && <div className="sub">{sub}</div>}
        </div>
      </div>
      <div className="tools">{children}</div>
    </header>
  );
}

/** A screen: slim bar on top, then a centred column. */
export function Page({ title, sub, back, actions, children, wide, heading }: { title: string; sub?: ReactNode; back?: string; actions?: ReactNode; children: ReactNode; wide?: boolean; heading?: ReactNode }) {
  return (
    <>
      <Bar title={title} sub={sub} back={back}>
        {actions}
      </Bar>
      <div className="page">
        <div className={`page-in${wide ? " wide" : ""}`}>
          {heading}
          {children}
        </div>
      </div>
    </>
  );
}

export function Modal({ title, onClose, children }: { title: ReactNode; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <div className="sheet-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="sheet" role="dialog" aria-modal="true">
        <div className="sheet-head">
          <h1>{title}</h1>
          <button className="icon sm" onClick={onClose} aria-label="Close">
            <X />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  );
}

export function Seg<T extends string>({ value, options, onChange }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void }) {
  return (
    <div className="seg" role="radiogroup">
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={value === o.value} className={value === o.value ? "on" : ""} onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Spinner() {
  return <span className="spinner" aria-label="Loading" />;
}

export function Loading({ error }: { error?: unknown }) {
  if (error) return <div className="empty err">{(error as Error).message}</div>;
  return (
    <div className="empty">
      <Spinner />
    </div>
  );
}

export function Empty({ icon, title, children, action }: { icon: ReactNode; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <div className="glyph">{icon}</div>
      <h2>{title}</h2>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

/** A button that runs an async action, shows a spinner meanwhile and toasts the error. */
export function Act({ onClick, children, className = "btn", confirm, disabled, title }: { onClick: () => Promise<unknown> | unknown; children: ReactNode; className?: string; confirm?: string; disabled?: boolean; title?: string }) {
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      className={className}
      title={title}
      aria-label={title}
      disabled={busy || disabled}
      onClick={async () => {
        if (confirm && !window.confirm(confirm)) return;
        setBusy(true);
        try {
          await onClick();
        } catch (e) {
          toastError(e);
        } finally {
          setBusy(false);
        }
      }}
    >
      {busy ? <Spinner /> : children}
    </button>
  );
}

// ---------- formatting ----------
export function ago(iso?: string | null): string {
  if (!iso) return "";
  const t = new Date(iso.includes("T") || iso.endsWith("Z") ? iso : iso.replace(" ", "T") + "Z").getTime();
  const s = Math.round((Date.now() - t) / 1000);
  if (s < 0) {
    const f = -s;
    if (f < 3600) return `in ${Math.max(1, Math.round(f / 60))}m`;
    if (f < 86400) return `in ${Math.round(f / 3600)}h`;
    return `in ${Math.round(f / 86400)}d`;
  }
  if (s < 45) return "now";
  if (s < 3600) return `${Math.round(s / 60)}m`;
  if (s < 86400) return `${Math.round(s / 3600)}h`;
  if (s < 86400 * 7) return `${Math.round(s / 86400)}d`;
  return new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
export const usd = (n?: number | null) => (n == null ? "—" : n < 0.01 && n > 0 ? "<$0.01" : `$${n.toFixed(2)}`);

const STATUS_TONE: Record<string, string> = { done: "ok", met: "ok", applied: "ok", allowed: "ok", active: "ok", failed: "bad", denied: "bad", budget: "bad", rejected: "bad", running: "ember", waiting: "warn", queued: "warn", pending: "warn", limit: "warn" };
export function StatusPill({ status }: { status: string }) {
  return <span className={`pill ${STATUS_TONE[status] ?? ""}`}>{status}</span>;
}

/** Read a file as base64 (without the data: prefix). */
export function fileToBase64(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).replace(/^data:[^,]*,/, ""));
    r.onerror = () => reject(r.error);
    r.readAsDataURL(file);
  });
}

/** Shrink a photo so its long edge is at most `max` pixels (what the model reads anyway). */
export async function shrinkImage(file: File, max = 1568): Promise<{ data: string; mediaType: string }> {
  if (file.type === "image/gif") return { data: await fileToBase64(file), mediaType: file.type };
  const bmp = await createImageBitmap(file).catch(() => null);
  if (!bmp || Math.max(bmp.width, bmp.height) <= max) return { data: await fileToBase64(file), mediaType: file.type };
  const scale = max / Math.max(bmp.width, bmp.height);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bmp.width * scale);
  canvas.height = Math.round(bmp.height * scale);
  canvas.getContext("2d")!.drawImage(bmp, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise<Blob>((res) => canvas.toBlob((b) => res(b!), "image/jpeg", 0.85));
  return { data: await fileToBase64(blob), mediaType: "image/jpeg" };
}

/** True on a laptop-sized screen (the sidebar is showing). */
export function useWide(): boolean {
  const q = "(min-width: 821px)";
  return useSyncExternalStore(
    (f) => {
      const m = matchMedia(q);
      m.addEventListener("change", f);
      return () => m.removeEventListener("change", f);
    },
    () => matchMedia(q).matches,
  );
}
