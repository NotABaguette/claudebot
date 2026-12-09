import { useState } from "react";
import { Link } from "wouter";
import { enc, post } from "../api.ts";
import type { Item, LiveApproval, LiveStep } from "../lane/store.ts";
import { chatStore } from "../lane/store.ts";
import type { Bot, Entry } from "../types.ts";
import { Act, Modal, ago, toast, toastError } from "../ui/kit.tsx";
import { Markdown } from "../ui/Markdown.tsx";

export function StepRow({ step }: { step: LiveStep }) {
  const [open, setOpen] = useState(false);
  const badge = step.running ? <span className="spinner" /> : step.exit === undefined || step.exit === null ? null : step.exit === 0 ? <span className="pill ok">exit 0</span> : <span className="pill bad">exit {step.exit}</span>;
  if (!step.command && step.output === undefined) return <span className="chip">{step.label}</span>;
  return (
    <div className="step">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="muted">{open ? "▾" : "▸"}</span>
        <span className="lbl">{step.label}</span>
        {badge}
      </button>
      {open && <pre>{step.output || (step.running ? "…" : "(no output kept)")}</pre>}
    </div>
  );
}

export function ApprovalCard({ chatId, a }: { chatId: string; a: LiveApproval }) {
  const decide = async (allow: boolean) => {
    try {
      await post(`/approvals/${enc(a.id)}`, { allow });
      chatStore(chatId).setApproval(a.id, allow ? "allowed" : "denied");
    } catch (e) {
      chatStore(chatId).setApproval(a.id, "error", (e as Error).message);
      toastError(e);
    }
  };
  return (
    <div className="approval">
      <div className="small">⚠️ Wants to run{a.reason ? ` — ${a.reason}` : ""}</div>
      <pre>{a.command}</pre>
      {a.state === "pending" ? (
        <div className="row">
          <Act className="btn small primary" onClick={() => decide(true)}>
            Allow
          </Act>
          <Act className="btn small danger" onClick={() => decide(false)}>
            Deny
          </Act>
        </div>
      ) : (
        <span className={`pill ${a.state === "allowed" ? "ok" : "bad"}`}>{a.state === "error" ? a.error ?? "error" : a.state}</span>
      )}
    </div>
  );
}

export function TeachEdit({ chatId, entry, onClose }: { chatId: string; entry: Entry; onClose: () => void }) {
  const [text, setText] = useState(entry.text);
  return (
    <Modal title="Edit to teach" onClose={onClose}>
      <div className="stack">
        <p className="muted small" style={{ margin: 0 }}>
          Rewrite the reply the way you wanted it. The Coach turns the difference into a preference this bot keeps.
        </p>
        <textarea className="input" rows={12} value={text} onChange={(e) => setText(e.target.value)} />
        <div className="row end">
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <Act
            className="btn primary"
            disabled={text.trim() === entry.text.trim() || !text.trim()}
            onClick={async () => {
              await post("/feedback/edit", { chatId, botId: entry.botId, before: entry.text, after: text });
              toast("Thanks — the bot will learn from this.");
              onClose();
            }}
          >
            Teach
          </Act>
        </div>
      </div>
    </Modal>
  );
}

function Rate({ chatId, entry }: { chatId: string; entry: Entry }) {
  const [rating, setRating] = useState(0);
  const [teach, setTeach] = useState(false);
  const rate = async (r: number) => {
    const next = rating === r ? 0 : r;
    setRating(next);
    try {
      await post("/feedback", { messageId: entry.id, chatId, botId: entry.botId, rating: next });
    } catch (e) {
      toastError(e);
    }
  };
  return (
    <div className={`actions${rating ? " on" : ""}`}>
      <button className={rating === 1 ? "on" : ""} onClick={() => rate(1)} title="Good reply">
        👍
      </button>
      <button className={rating === -1 ? "on" : ""} onClick={() => rate(-1)} title="Bad reply">
        👎
      </button>
      <button onClick={() => setTeach(true)} title="Edit to teach">
        ✏️
      </button>
      <button onClick={() => navigator.clipboard?.writeText(entry.text).then(() => toast("Copied"))} title="Copy">
        ⧉
      </button>
      {teach && <TeachEdit chatId={chatId} entry={entry} onClose={() => setTeach(false)} />}
    </div>
  );
}

export function ItemView({ chatId, item, bots }: { chatId: string; item: Item; bots: Map<string, Bot> }) {
  const e = item.entry;
  if (item.system) {
    const cls = `note${item.system.tone === "error" ? " error" : ""}`;
    if (item.system.tone === "cloud") {
      return (
        <div className="msg">
          <div className="avatar">☁️</div>
          <div className="body cloud">
            <div className="who">
              {item.bot?.name ?? "Background run"} <span className="time">{ago(e.at)}</span>
              {e.runId && (
                <Link href={`/runs/${e.runId}`} className="small">
                  open run
                </Link>
              )}
            </div>
            <Markdown text={e.text} />
          </div>
        </div>
      );
    }
    return (
      <div className={cls}>
        {e.text}
        {e.runId && (
          <>
            {" · "}
            <Link href={`/runs/${e.runId}`}>open</Link>
          </>
        )}
        {item.system.approval && <ApprovalCard chatId={chatId} a={item.system.approval} />}
      </div>
    );
  }
  if (e.kind === "user") {
    return (
      <div className={`msg user${item.pending ? " pending" : ""}`}>
        <div style={{ maxWidth: "100%", display: "flex", flexDirection: "column", alignItems: "flex-end" }}>
          <div className="bubble">{e.text}</div>
          {!!e.attachments?.length && (
            <div className="attach">
              {e.attachments.map((a, n) =>
                item.pending || item.failed ? (
                  <span key={n}>📎 {a.name}</span>
                ) : (
                  <a key={n} href={`/chats/${enc(chatId)}/entries/${enc(e.id)}/attachments/${n}`} target="_blank" rel="noopener noreferrer">
                    📎 {a.name}
                  </a>
                ),
              )}
            </div>
          )}
          {item.failed && (
            <div className="failed">
              Not sent: {item.failed}{" "}
              <button
                className="btn small"
                onClick={() => {
                  chatStore(chatId).dismiss(item.key);
                  void chatStore(chatId).send(e.text);
                }}
              >
                Retry
              </button>
            </div>
          )}
        </div>
      </div>
    );
  }
  if (e.kind === "handoff") {
    const from = bots.get(e.botId ?? "");
    const to = bots.get(e.toBotId ?? "");
    return <div className="handoff">{from && to ? `${from.emoji ?? "🤖"} ${from.name} → ${to.emoji ?? "🤖"} ${to.name}` : "handoff"}</div>;
  }
  if (e.kind === "note" || e.kind === "goal") {
    return (
      <div className="note">
        {e.text}
        {e.runId && (
          <>
            {" · "}
            <Link href={`/runs/${e.runId}`}>open run</Link>
          </>
        )}
      </div>
    );
  }
  // a bot's turn
  const bot = item.bot ?? (e.botId ? bots.get(e.botId) : undefined);
  const steps: LiveStep[] = item.steps?.length ? item.steps : (e.steps ?? []).map((s) => ({ label: s.label, exit: s.exit, command: s.label.startsWith("$") }));
  return (
    <div className="msg">
      <div className="avatar">{bot?.emoji ?? "🤖"}</div>
      <div className="body">
        <div className="who">
          {bot?.name ?? "Bot"} <span className="time">{ago(e.at)}</span>
          {item.stopped && <span className="pill">stopped</span>}
        </div>
        {!!steps.length && (
          <div className="steps">
            {steps.map((s, i) => (
              <StepRow key={i} step={s} />
            ))}
          </div>
        )}
        {item.approvals?.map((a) => <ApprovalCard key={a.id} chatId={chatId} a={a} />)}
        {e.text && <Markdown text={e.text} streaming={item.live} />}
        {item.live && item.status && (
          <div className="status">
            <span className="spinner" /> {item.status}…
          </div>
        )}
        {item.live && !item.status && !e.text && (
          <div className="status">
            <span className="spinner" />
          </div>
        )}
        {!item.live && e.canRate && e.text && <Rate chatId={chatId} entry={e} />}
      </div>
    </div>
  );
}
