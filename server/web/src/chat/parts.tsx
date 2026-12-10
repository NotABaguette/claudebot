import { ArrowRight, BookOpen, Brain, Check, ChevronDown, ChevronRight, Cloud, Copy, FilePen, FileText, Globe, Info, ListTodo, MessageCircleQuestion, Network, Newspaper, Paperclip, Pencil, Plug, Repeat2, RotateCcw, ShieldAlert, Sparkles, SquareTerminal, ThumbsDown, ThumbsUp, TriangleAlert, Wrench } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "wouter";
import { enc, post } from "../api.ts";
import type { Item, LiveApproval, LiveStep } from "../lane/store.ts";
import { chatStore, toolLabel } from "../lane/store.ts";
import type { Bot, Entry } from "../types.ts";
import { Avatar, nameStyle } from "../ui/Avatar.tsx";
import { Act, Modal, Spinner, ago, toast, toastError } from "../ui/kit.tsx";
import { Markdown } from "../ui/Markdown.tsx";

const TOOL_ICON: Record<string, ReactNode> = {
  save_page: <BookOpen />,
  remember: <Brain />,
  load_skill: <Sparkles />,
  propose_skill: <Sparkles />,
  read_file: <FileText />,
  write_file: <FilePen />,
  edit_file: <FilePen />,
  start_background_task: <Cloud />,
  handoff: <ArrowRight />,
  web_search: <Globe />,
  read_page: <Newspaper />,
  crawl_site: <Network />,
  find_tools: <Plug />,
  call_tool: <Plug />,
  memory: <Brain />,
  background_tasks: <Cloud />,
  todo: <ListTodo />,
  ask_user: <MessageCircleQuestion />,
};

function stepIcon(step: LiveStep): ReactNode {
  if (step.command || step.label.startsWith("$")) return <SquareTerminal />;
  if (step.tool && TOOL_ICON[step.tool]) return TOOL_ICON[step.tool];
  return <Wrench />;
}

/** Saved steps from older turns may carry an emoji in front; the icon says it now. */
const cleanLabel = (l: string) => l.replace(/^[\p{Extended_Pictographic}️‍\s]+(?=\S)/u, "");

export function StepRow({ step }: { step: LiveStep }) {
  const [open, setOpen] = useState(false);
  const isCmd = step.command || step.label.startsWith("$");
  const label = isCmd ? step.label.replace(/^\$\s*/, "") : cleanLabel(step.label);
  const end = step.running ? <Spinner /> : step.exit == null ? null : step.exit === 0 ? <Check className="exit-ok" aria-label="exit 0" /> : <span className="exit-bad">exit {step.exit}</span>;
  const expandable = isCmd && (step.output !== undefined || step.running);
  if (!expandable) {
    return (
      <div className="step">
        <div className="head">
          {stepIcon(step)}
          <span className={`lbl${isCmd ? "" : " plain"}`}>{label}</span>
          {end}
        </div>
      </div>
    );
  }
  return (
    <div className="step">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}>
        {open ? <ChevronDown /> : <ChevronRight />}
        <span className="lbl">{label}</span>
        {end}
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
      <div className="q">
        <ShieldAlert /> Allow this?{a.reason ? <span className="muted" style={{ fontWeight: 450 }}> {a.reason}</span> : null}
      </div>
      <pre>{a.command}</pre>
      {a.state === "pending" ? (
        <div className="row">
          <Act className="btn sm dark" onClick={() => decide(true)}>
            Allow
          </Act>
          <Act className="btn sm" onClick={() => decide(false)}>
            Deny
          </Act>
        </div>
      ) : (
        <span className={`pill ${a.state === "allowed" ? "ok" : "bad"}`} style={{ justifySelf: "start" }}>
          {a.state === "error" ? a.error ?? "Error" : a.state === "allowed" ? "Allowed" : "Denied"}
        </span>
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
              toast("Thanks. The bot will learn from this.");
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

/** What a message offers for retry and edit; Chat.tsx works it out for the whole thread. */
export interface RedoCtl {
  /** A reply is being written or waits: nothing can be redone until it finishes. */
  busy: boolean;
  /** This is the latest reply, so it can be asked again. */
  latest: boolean;
  /** Your last message, which "Retry" after a failed reply answers again. */
  lastUserId?: string;
  /** How many messages come after this one (an edit takes them out). */
  after: number;
  /** Nothing has been said since this reply, so a question it ends on can still be answered with a tap. */
  answerable?: boolean;
}

const copy = (text: string) => navigator.clipboard?.writeText(text).then(() => toast("Copied"), toastError);

function regenerate(chatId: string, entryId: string) {
  chatStore(chatId).redo(entryId).catch(toastError);
}

export function EditMessage({ chatId, entry, after, onClose }: { chatId: string; entry: Entry; after: number; onClose: () => void }) {
  const [text, setText] = useState(entry.text);
  return (
    <Modal title="Edit your message" onClose={onClose}>
      <div className="stack">
        <p className="muted small" style={{ margin: 0 }}>
          {after > 0
            ? `The ${after === 1 ? "reply" : `${after} messages`} after it will be taken out of the conversation and the bots will answer again. Changes they already made (files, memory, pages) stay.`
            : "The bots will answer the new version."}
          {entry.attachments?.length ? " Attachments are kept." : ""}
        </p>
        <textarea className="input" rows={8} value={text} onChange={(e) => setText(e.target.value)} autoFocus />
        <div className="row end">
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <Act
            className="btn primary"
            disabled={!text.trim() || text === entry.text}
            onClick={async () => {
              await chatStore(chatId).redo(entry.id, text);
              onClose();
            }}
          >
            Send
          </Act>
        </div>
      </div>
    </Modal>
  );
}

function UserActions({ chatId, entry, ctl }: { chatId: string; entry: Entry; ctl?: RedoCtl }) {
  const [editing, setEditing] = useState(false);
  return (
    <div className="actions">
      {entry.text && (
        <button className="icon sm" onClick={() => copy(entry.text)} title="Copy" aria-label="Copy">
          <Copy />
        </button>
      )}
      {ctl && !ctl.busy && (
        <button className="icon sm" onClick={() => setEditing(true)} title="Edit and send again" aria-label="Edit and send again">
          <Pencil />
        </button>
      )}
      {editing && <EditMessage chatId={chatId} entry={entry} after={ctl?.after ?? 0} onClose={() => setEditing(false)} />}
    </div>
  );
}

function Rate({ chatId, entry, ctl }: { chatId: string; entry: Entry; ctl?: RedoCtl }) {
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
      <button className={`icon sm${rating === 1 ? " on" : ""}`} onClick={() => rate(1)} title="Good reply" aria-label="Good reply" aria-pressed={rating === 1}>
        <ThumbsUp />
      </button>
      <button className={`icon sm${rating === -1 ? " on" : ""}`} onClick={() => rate(-1)} title="Bad reply" aria-label="Bad reply" aria-pressed={rating === -1}>
        <ThumbsDown />
      </button>
      <button className="icon sm" onClick={() => setTeach(true)} title="Edit to teach" aria-label="Edit to teach">
        <Pencil />
      </button>
      <button className="icon sm" onClick={() => copy(entry.text)} title="Copy" aria-label="Copy">
        <Copy />
      </button>
      {ctl?.latest && !ctl.busy && (
        <button className="icon sm" onClick={() => regenerate(chatId, entry.id)} title="Answer again" aria-label="Answer again">
          <RotateCcw />
        </button>
      )}
      {teach && <TeachEdit chatId={chatId} entry={entry} onClose={() => setTeach(false)} />}
    </div>
  );
}

function RunLink({ runId, children = "Open run" }: { runId?: string; children?: ReactNode }) {
  return runId ? <Link href={`/runs/${runId}`}>{children}</Link> : null;
}

/** A run's note already carries a cloud icon, so the cloud its text starts with (for Telegram) is left out. */
const plain = (text: string) => text.replace(/^☁️\s*/, "");

/** A bot's reply that holds nothing to show: no words, no steps, no approval, no question. */
export const isEmptyReply = (item: Item) => item.entry.kind === "bot" && !item.system && !item.entry.text && !item.steps?.length && !item.entry.steps?.length && !item.approvals?.length && !item.entry.ask;

/** A background run that ended: the line saying how, and its report, which stays in the chat after a reload. */
function RunEnded({ entry: e }: { entry: Entry }) {
  const long = (e.report?.length ?? 0) > 900;
  const [open, setOpen] = useState(!long);
  return (
    <div className="run-ended">
      <div className="notice">
        <Cloud />
        <span>
          {plain(e.text)} · <RunLink runId={e.runId!} />
        </span>
      </div>
      <div className={`run-report${open ? "" : " clipped"}`}>
        <Markdown text={e.report!} />
      </div>
      {long && (
        <button className="btn ghost sm" onClick={() => setOpen(!open)}>
          {open ? "Show less" : "Show the whole report"}
        </button>
      )}
    </div>
  );
}

export function ItemView({ chatId, item, bots, ctl }: { chatId: string; item: Item; bots: Map<string, Bot>; ctl?: RedoCtl }) {
  const e = item.entry;
  if (item.system) {
    if (item.system.tone === "cloud") {
      const bot = [...bots.values()].find((b) => b.name === item.bot?.name);
      return (
        <div className="msg cloud-msg">
          {bot ? <Avatar bot={bot} /> : <span className="ava"><Cloud style={{ width: 18, height: 18 }} /></span>}
          <div className="body">
            <div className="who" style={nameStyle(bot?.id)}>
              <span className="who-name">{item.bot?.name ?? "Background run"}</span>
              <span className="pill" style={{ height: 19, fontFamily: "var(--text)" }}>
                <Cloud /> background
              </span>
              <span className="time">{ago(e.at)}</span>
            </div>
            <div className="text">
              <Markdown text={e.text} />
            </div>
            <span className="small">
              <RunLink runId={e.runId}>See what it did</RunLink>
            </span>
          </div>
        </div>
      );
    }
    return (
      <>
        <div className={`notice${item.system.tone === "error" ? " error" : ""}`}>
          {item.system.tone === "error" ? <TriangleAlert /> : item.system.approval ? <ShieldAlert /> : e.runId ? <Cloud /> : <Info />}
          <span>
            {e.text}
            {e.runId && !item.system.approval && (
              <>
                {" · "}
                <RunLink runId={e.runId}>Open</RunLink>
              </>
            )}
            {item.system.tone === "error" && item.key.startsWith("err-") && ctl?.lastUserId && !ctl.busy && (
              <button className="btn sm" onClick={() => regenerate(chatId, ctl.lastUserId!)}>
                <RotateCcw /> Retry
              </button>
            )}
          </span>
        </div>
        {item.system.approval && <ApprovalCard chatId={chatId} a={item.system.approval} />}
      </>
    );
  }
  if (e.kind === "user") {
    return (
      <div className={`msg you${item.pending ? " pending" : ""}`}>
        <div className="col">
          {e.text && <div className="bubble">{e.text}</div>}
          {!!e.attachments?.length && (
            <div className="attach">
              {e.attachments.map((a, n) =>
                item.pending || item.failed ? (
                  <span key={n}>
                    <Paperclip /> {a.name}
                  </span>
                ) : (
                  <a key={n} href={`/chats/${enc(chatId)}/entries/${enc(e.id)}/attachments/${n}`} target="_blank" rel="noopener noreferrer">
                    <Paperclip /> {a.name}
                  </a>
                ),
              )}
            </div>
          )}
          {!item.pending && !item.failed && <UserActions chatId={chatId} entry={e} ctl={ctl} />}
          {item.failed && (
            <div className="failed">
              <TriangleAlert style={{ width: 15, height: 15 }} /> Not sent: {item.failed}
              <button
                className="btn sm"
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
    return (
      <div className="handoff">
        <span>
          {from && <Avatar bot={from} size="xs" />} {from?.name ?? "A bot"} <Repeat2 /> {to?.name ?? "another bot"} {to && <Avatar bot={to} size="xs" />}
        </span>
      </div>
    );
  }
  if (e.kind === "note" && e.runId && e.report) return <RunEnded entry={e} />;
  if (e.kind === "note" || e.kind === "goal") {
    return (
      <div className="notice">
        {e.kind === "goal" ? <Sparkles /> : e.runId ? <Cloud /> : <Info />}
        <span>
          {e.runId ? plain(e.text) : e.text}
          {e.runId && (
            <>
              {" · "}
              <RunLink runId={e.runId} />
            </>
          )}
        </span>
      </div>
    );
  }
  // a bot's turn (one that may stay silent takes no room until it says or does something)
  if (item.quiet && item.live && !e.text && !item.steps?.length && !item.approvals?.length) return null;
  // (and a finished reply with nothing in it is not a message)
  if (!item.live && isEmptyReply(item)) return null;
  const bot = (e.botId ? bots.get(e.botId) : undefined) ?? (item.bot ? { ...item.bot } : undefined);
  const steps: LiveStep[] = item.steps?.length ? item.steps : (e.steps ?? []).map((s) => (s.label.startsWith("$") ? { label: s.label, exit: s.exit, command: true } : { label: toolLabel(s.label), tool: s.label, exit: s.exit }));
  return (
    <div className="msg">
      <Avatar bot={bot} />
      <div className="body">
        <div className="who" style={nameStyle(bot?.id)}>
          <span className="who-name">{bot?.name ?? "Bot"}</span>
          <span className="time">{ago(e.at)}</span>
          {item.stopped && <span className="pill">stopped</span>}
        </div>
        {!!steps.length && (
          <div className="worklog">
            {steps.map((s, i) => (
              <StepRow key={i} step={s} />
            ))}
          </div>
        )}
        {item.approvals?.map((a) => <ApprovalCard key={a.id} chatId={chatId} a={a} />)}
        {e.text && (
          <div className="text">
            <Markdown text={e.text} streaming={item.live} />
          </div>
        )}
        {!item.live && e.ask && ctl?.answerable && !ctl.busy && (
          <div className="answers" role="group" aria-label={e.ask.question}>
            {e.ask.options.map((o) => (
              <button key={o} className="chip" onClick={() => void chatStore(chatId).send(o, [])}>
                {o}
              </button>
            ))}
            {e.ask.other && <span className="muted small">or type your own answer below</span>}
          </div>
        )}
        {item.live && item.status && (
          <div className="status">
            <Spinner /> {item.status[0].toUpperCase() + item.status.slice(1)}…
          </div>
        )}
        {item.live && !item.status && !e.text && (
          <span className="typing" aria-label="Thinking">
            <i />
            <i />
            <i />
          </span>
        )}
        {!item.live && e.canRate && e.text && <Rate chatId={chatId} entry={e} ctl={ctl} />}
        {!item.live && !(e.canRate && e.text) && ctl?.latest && !ctl.busy && (
          <div className="actions on">
            {e.text && (
              <button className="icon sm" onClick={() => copy(e.text)} title="Copy" aria-label="Copy">
                <Copy />
              </button>
            )}
            <button className="icon sm" onClick={() => regenerate(chatId, e.id)} title="Answer again" aria-label="Answer again">
              <RotateCcw />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
