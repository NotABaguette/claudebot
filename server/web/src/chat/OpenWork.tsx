import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, ChevronUp, Hourglass, ListTodo, Play, Plus, X } from "lucide-react";
import { useState } from "react";
import { Link } from "wouter";
import { enc, get, newId, patch, post } from "../api.ts";
import { qc } from "../queries.ts";
import type { Bot, Todo } from "../types.ts";
import { Avatar } from "../ui/Avatar.tsx";
import { Act, toastError } from "../ui/kit.tsx";

const STAGE: Record<string, string> = { queued: "Queued", in_progress: "In progress", for_review: "For review", done: "Done", canceled: "Canceled" };
const isTask = (t: Todo) => t.body != null && !!t.stage;
const where = (t: Todo) => (isTask(t) && t.runStatus !== "waiting" ? STAGE[t.stage!] : t.status === "waiting" ? "Waiting on you" : t.runStatus === "running" ? "Running" : t.runStatus === "queued" ? "Queued" : t.runStatus === "waiting" ? "Needs your approval" : "Open");

/**
 * What this chat still owes you: work a bot started and has not delivered, follow-ups it promised, things waiting
 * on you. The bots keep the list and see it at the start of every turn; you can close, drop or add items.
 */
export function OpenWork({ chatId, bots, open, onToggle }: { chatId: string; bots: Map<string, Bot>; open: boolean; onToggle: () => void }) {
  const q = useQuery({ queryKey: ["todos", chatId], queryFn: () => get<Todo[]>(`/chats/${enc(chatId)}/todos`) });
  const [adding, setAdding] = useState("");
  const [shown, setShown] = useState<number | null>(null);
  const items = q.data ?? [];
  if (!items.length && !open) return null;
  const refresh = () => qc.invalidateQueries({ queryKey: ["todos", chatId] });
  const set = (t: Todo, status: "done" | "dropped") => patch(`/chats/${enc(chatId)}/todos/${t.n}`, { status, note: status === "done" ? "closed by you" : "dropped by you" }).then(refresh);
  const waiting = items.filter((t) => t.status === "waiting" || t.runStatus === "waiting").length;
  const start = (t: Todo) => post(`/chats/${enc(chatId)}/tasks/${t.n}/start`, {}).then(refresh).catch(toastError);
  // an answer to a task's question goes to the chat like any reply, where the bot that asked picks it up
  const answer = (t: Todo, option: string) => post(`/chats/${enc(chatId)}/messages`, { clientId: newId("ans").replace("_", "-"), text: `#${t.n}: ${option}`, attachments: [] }).then(refresh).catch(toastError);
  return (
    <div className={`open-work${open ? " open" : ""}`}>
      <button className="head" onClick={onToggle} aria-expanded={open}>
        <ListTodo />
        <span className="n-open">{items.length ? `${items.length} open` : "Nothing open"}</span>
        {!open && items.length > 0 && <span className="titles">{items.map((t) => t.title).join(" · ")}</span>}
        {!open && waiting > 0 && (
          <span className="pill warn">
            <Hourglass /> {waiting} waiting on you
          </span>
        )}
        <span className="grow" />
        {open ? <ChevronUp /> : <ChevronDown />}
      </button>
      {open && (
        <div className="body">
          {!items.length && <p className="muted small">Nothing is owed right now. When a bot starts background work or promises a follow-up, it shows up here until the result has reached you.</p>}
          {items.map((t) => {
            const state = where(t);
            return (
              <div key={t.n} className="row-item">
                <span className="num">#{t.n}</span>
                <span className="main-col">
                  <span className="t">{t.title}</span>
                  <span className="s">
                    {t.owner && bots.get(t.owner) ? (
                      <>
                        <Avatar bot={bots.get(t.owner)} size="xs" /> {bots.get(t.owner)!.name}
                      </>
                    ) : (
                      "Added by you"
                    )}
                    {isTask(t) ? (t.statusLine ? ` · ${t.statusLine}` : "") : t.note ? ` · ${t.note}` : ""}
                    {isTask(t) && (
                      <>
                        {" · "}
                        <a href="#" onClick={(e) => (e.preventDefault(), setShown(shown === t.n ? null : t.n))}>
                          {shown === t.n ? "hide details" : "details"}
                        </a>
                      </>
                    )}
                    {t.runId && (
                      <>
                        {" · "}
                        <Link href={`/runs/${t.runId}`}>open run</Link>
                      </>
                    )}
                  </span>
                  {isTask(t) && t.stage === "queued" && t.wake && <span className="s">Wakes when: {t.wake}</span>}
                  {isTask(t) && t.stage === "for_review" && t.question && (
                    <span className="task-q">
                      <span className="q">{t.question.question}</span>
                      <span className="opts">
                        {t.question.options.map((o, i) => (
                          <button key={o} className={`btn sm${i === t.question!.recommended ? " primary" : ""}`} onClick={() => answer(t, o)}>
                            {o}
                            {i === t.question!.recommended ? " (recommended)" : ""}
                          </button>
                        ))}
                      </span>
                    </span>
                  )}
                  {shown === t.n && t.body && <pre className="task-body">{t.body}</pre>}
                </span>
                <span className={`pill${state === "Running" || state === "In progress" ? " ember" : state === "Waiting on you" || state === "Needs your approval" || state === "For review" ? " warn" : ""}`}>{state}</span>
                {isTask(t) && t.stage === "queued" && !t.runStatus && (
                  <Act className="icon sm" title="Start a worker on it" onClick={() => start(t)}>
                    <Play />
                  </Act>
                )}
                <Act className="icon sm" title="Done: its result has reached me" onClick={() => set(t, "done")}>
                  <Check />
                </Act>
                <Act className="icon sm" title="Drop it: I no longer want this" onClick={() => set(t, "dropped")}>
                  <X />
                </Act>
              </div>
            );
          })}
          <form
            className="row"
            style={{ flexWrap: "nowrap" }}
            onSubmit={(e) => {
              e.preventDefault();
              if (adding.trim().length < 3) return;
              post(`/chats/${enc(chatId)}/todos`, { title: adding.trim() })
                .then(() => (setAdding(""), refresh()))
                .catch(toastError);
            }}
          >
            <input className="input" value={adding} onChange={(e) => setAdding(e.target.value)} placeholder="Add something the team should not forget" maxLength={160} aria-label="Add to open work" />
            <button className="btn" disabled={adding.trim().length < 3}>
              <Plus /> Add
            </button>
          </form>
        </div>
      )}
    </div>
  );
}
