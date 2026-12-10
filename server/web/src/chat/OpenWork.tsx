import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, ChevronUp, Hourglass, ListTodo, Plus, X } from "lucide-react";
import { useState } from "react";
import { Link } from "wouter";
import { enc, get, patch, post } from "../api.ts";
import { qc } from "../queries.ts";
import type { Bot, Todo } from "../types.ts";
import { Avatar } from "../ui/Avatar.tsx";
import { Act, toastError } from "../ui/kit.tsx";

const where = (t: Todo) => (t.status === "waiting" ? "Waiting on you" : t.runStatus === "running" ? "Running" : t.runStatus === "queued" ? "Queued" : t.runStatus === "waiting" ? "Needs your approval" : "Open");

/**
 * What this chat still owes you: work a bot started and has not delivered, follow-ups it promised, things waiting
 * on you. The bots keep the list and see it at the start of every turn; you can close, drop or add items.
 */
export function OpenWork({ chatId, bots, open, onToggle }: { chatId: string; bots: Map<string, Bot>; open: boolean; onToggle: () => void }) {
  const q = useQuery({ queryKey: ["todos", chatId], queryFn: () => get<Todo[]>(`/chats/${enc(chatId)}/todos`) });
  const [adding, setAdding] = useState("");
  const items = q.data ?? [];
  if (!items.length && !open) return null;
  const refresh = () => qc.invalidateQueries({ queryKey: ["todos", chatId] });
  const set = (t: Todo, status: "done" | "dropped") => patch(`/chats/${enc(chatId)}/todos/${t.n}`, { status, note: status === "done" ? "closed by you" : "dropped by you" }).then(refresh);
  const waiting = items.filter((t) => t.status === "waiting" || t.runStatus === "waiting").length;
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
                    {t.note ? ` · ${t.note}` : ""}
                    {t.runId && (
                      <>
                        {" · "}
                        <Link href={`/runs/${t.runId}`}>open run</Link>
                      </>
                    )}
                  </span>
                </span>
                <span className={`pill${state === "Running" ? " ember" : state === "Waiting on you" || state === "Needs your approval" ? " warn" : ""}`}>{state}</span>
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
