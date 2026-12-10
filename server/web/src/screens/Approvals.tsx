import { useQuery } from "@tanstack/react-query";
import { Ban, Hand, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { useState } from "react";
import { del, enc, get, post, put } from "../api.ts";
import { qc } from "../queries.ts";
import type { Rule } from "../types.ts";
import { Act, Field, Loading, toast, toastError } from "../ui/kit.tsx";

/**
 * Settings: how risky actions are handled. Your own rules (always block, or always ask), and the optional
 * reviewer that looks at a flagged action before you are asked about it.
 */
export function ApprovalSettings() {
  const review = useQuery({ queryKey: ["review"], queryFn: () => get<{ mode: "off" | "on" }>("/settings/review") });
  const rules = useQuery({ queryKey: ["rules"], queryFn: () => get<Rule[]>("/rules") });
  const [kind, setKind] = useState<"command" | "tool">("command");
  const [action, setAction] = useState<"ask" | "block">("ask");
  const [pattern, setPattern] = useState("");
  const [note, setNote] = useState("");
  const on = review.data?.mode === "on";
  const add = async () => {
    await post("/rules", { kind, action, pattern: pattern.trim(), note: note.trim() || undefined });
    setPattern("");
    setNote("");
    await qc.invalidateQueries({ queryKey: ["rules"] });
    toast("Rule added");
  };
  return (
    <>
      <div className="section-title">
        <h2>
          <ShieldCheck /> Approvals
        </h2>
      </div>
      <div className="card stack">
        {review.isLoading ? (
          <Loading error={review.error} />
        ) : (
          <label className="extra">
            <input
              type="checkbox"
              className="switch"
              checked={on}
              onChange={(e) =>
                put("/settings/review", { mode: e.target.checked ? "on" : "off" })
                  .then(() => qc.invalidateQueries({ queryKey: ["review"] }))
                  .catch(toastError)
              }
            />
            <ShieldCheck />
            <span className="main-col">
              <b>Auto review</b>
              <span className="muted small">
                Off: every risky action waits for your tap. On: a separate reviewer first checks the action against what you yourself wrote in the chat. If your own words clearly ask for it, it runs and is logged; otherwise you are asked as before, with the reviewer's reason. It only sees your messages, never what a bot, a web page or a file said. It cannot refuse an action, and it is never asked about your rules below, bots set to ask every time, or code it cannot read.
              </span>
              <span className="muted small">It is one extra call to your Build model for each flagged action, and it is only as careful as that model. Leave it off with a weak or free model.</span>
            </span>
          </label>
        )}

        <h3 style={{ margin: "6px 0 0", fontSize: 15 }}>Your rules</h3>
        <p className="muted small" style={{ margin: 0 }}>
          A rule applies to every bot, in chat and in background runs, from the next command on. <b>Block</b> refuses the action. <b>Ask first</b> always waits for you, even with Auto review on. A command rule matches when the command contains the text (or matches <span className="mono">/a regex/</span>); a tool rule matches a tool's name, with <span className="mono">*</span> as a wildcard.
        </p>
        {rules.isLoading ? (
          <Loading error={rules.error} />
        ) : rules.data?.length ? (
          <div className="list">
            {rules.data.map((r) => (
              <div key={r.id} className="item wrap">
                {r.action === "block" ? <Ban /> : <Hand />}
                <span className="main-col">
                  <span className="t mono">{r.pattern}</span>
                  <span className="s">
                    {r.kind === "command" ? "Command" : r.kind === "tool" ? "Tool" : "Host"}
                    {r.note ? ` · ${r.note}` : ""}
                  </span>
                </span>
                <span className={`pill ${r.action === "block" ? "bad" : "warn"}`}>{r.action === "block" ? "Blocked" : "Asks first"}</span>
                <Act className="icon sm" title="Remove this rule" confirm={`Remove the rule for "${r.pattern}"?`} onClick={() => del(`/rules/${enc(r.id)}`).then(() => qc.invalidateQueries({ queryKey: ["rules"] }))}>
                  <Trash2 />
                </Act>
              </div>
            ))}
          </div>
        ) : (
          <div className="card tint muted small">No rules yet. Examples: block <span className="mono">git push --force</span>, or ask first for any tool named <span className="mono">*send_email*</span>.</div>
        )}
        <div className="row" style={{ alignItems: "flex-end", gap: 10 }}>
          <Field label="Applies to">
            <select className="input" value={kind} onChange={(e) => setKind(e.target.value as "command")}>
              <option value="command">A command</option>
              <option value="tool">A tool</option>
            </select>
          </Field>
          <div className="grow" style={{ minWidth: 180 }}>
            <Field label={kind === "command" ? "Containing" : "Named"}>
              <input className="input mono" value={pattern} onChange={(e) => setPattern(e.target.value)} placeholder={kind === "command" ? "git push --force" : "*send_email*"} maxLength={500} />
            </Field>
          </div>
          <Field label="Then">
            <select className="input" value={action} onChange={(e) => setAction(e.target.value as "ask")}>
              <option value="ask">Ask me first</option>
              <option value="block">Block it</option>
            </select>
          </Field>
          <div className="grow" style={{ minWidth: 140 }}>
            <Field label="Note (optional)">
              <input className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="why" maxLength={200} />
            </Field>
          </div>
          <Act className="btn" disabled={pattern.trim().length < 2} onClick={add}>
            <Plus /> Add rule
          </Act>
        </div>
      </div>
    </>
  );
}
