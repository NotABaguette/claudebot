import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, ExternalLink, Plug, Plus, RotateCw } from "lucide-react";
import { useState } from "react";
import { del, enc, get, patch, post } from "../api.ts";
import { useChats } from "../queries.ts";
import { Act, Field, Loading, Modal, Seg, toast } from "../ui/kit.tsx";

type Mode = "allow" | "ask" | "off";
interface Connection {
  id: string;
  name: string;
  kind: "remote" | "stdio";
  command?: string;
  url: string;
  auth: "none" | "bearer" | "oauth";
  chatId: string | null;
  botIds: string[] | null;
  enabled: boolean;
  status: string;
  lastError: string | null;
  origin: string;
  tools: { name: string; description: string; mode: Mode; approved: boolean; readOnly: boolean }[];
  needsReview: number;
}

const MODES: { value: Mode; label: string }[] = [
  { value: "allow", label: "Allow" },
  { value: "ask", label: "Ask" },
  { value: "off", label: "Off" },
];

/** Settings → Connections: remote MCP servers the bots can use (mcphub.ts on the server). */
export function Connections() {
  const q = useQuery({ queryKey: ["connections"], queryFn: () => get<Connection[]>("/connections") });
  const [adding, setAdding] = useState(false);
  const [signIn, setSignIn] = useState<{ name: string; url: string } | null>(null);
  return (
    <>
      <div className="section-title">
        <h2>
          <Plug /> Connections
        </h2>
        <button className="btn sm" onClick={() => setAdding(true)}>
          <Plus /> Add
        </button>
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        MCP servers your bots can use, in chat and in background runs: a service at a URL, or a server that runs on a team's machine. Keys and sign-ins stay on your server; each call is logged. Tools that only read run on their own; the rest ask you first until you say otherwise.
      </p>
      {signIn && (
        <div className="card tint row">
          <span className="grow">Sign in to {signIn.name} to finish connecting.</span>
          <a className="btn sm primary" href={signIn.url} target="_blank" rel="noopener noreferrer" onClick={() => setTimeout(() => setSignIn(null), 1000)}>
            <ExternalLink /> Sign in
          </a>
        </div>
      )}
      {!q.data ? (
        <Loading error={q.error} />
      ) : !q.data.length ? (
        <div className="card muted small">Nothing connected yet. Add a server by its URL (for example https://mcp.example.com/mcp).</div>
      ) : (
        q.data.map((c) => <ConnectionCard key={c.id} c={c} refresh={() => q.refetch()} onSignIn={(url) => setSignIn({ name: c.name, url })} />)
      )}
      {adding && (
        <AddConnection
          onClose={() => setAdding(false)}
          onAdded={(name, url) => {
            setAdding(false);
            void q.refetch();
            if (url) setSignIn({ name, url });
          }}
        />
      )}
    </>
  );
}

function statusPill(c: Connection) {
  if (!c.enabled) return <span className="pill">Off</span>;
  if (c.status === "connected") return <span className="pill ok">Connected</span>;
  if (c.status === "needs_auth") return <span className="pill warn">Needs sign-in</span>;
  if (c.status === "error") return <span className="pill bad">{c.kind === "stdio" ? "Didn't start" : "Can't connect"}</span>;
  if (c.status === "pending") return <span className="pill">Starts when first used</span>;
  return <span className="pill">{c.status}</span>;
}

function ConnectionCard({ c, refresh, onSignIn }: { c: Connection; refresh: () => void; onSignIn: (url: string) => void }) {
  const [open, setOpen] = useState(false);
  const chats = useChats();
  const scope = c.chatId ? `only in ${chats.data?.find((x) => x.id === c.chatId)?.title ?? "one chat"}` : "every chat";
  const reconnect = async () => {
    const r = await post<{ status: string; authorizeUrl?: string }>(`/connections/${enc(c.id)}/refresh`);
    if (r.authorizeUrl) onSignIn(r.authorizeUrl);
    else toast(r.status === "connected" ? "Connected" : "Still can't connect");
    refresh();
  };
  return (
    <div className="card stack">
      <div className="row">
        <button className="icon sm" onClick={() => setOpen(!open)} aria-label={open ? "Hide tools" : "Show tools"}>
          {open ? <ChevronDown /> : <ChevronRight />}
        </button>
        <div className="grow">
          <div>
            <b>{c.name}</b> {statusPill(c)} {c.origin === "skill" && <span className="pill">from a skill</span>}
          </div>
          <div className="muted small mono">{c.kind === "stdio" ? c.command : c.url}</div>
          <div className="muted small">
            {c.tools.length} tool{c.tools.length === 1 ? "" : "s"} · {scope}
            {c.kind === "stdio" ? " · runs on the team machine" : c.auth === "oauth" ? " · signed in" : c.auth === "bearer" ? " · key" : ""}
          </div>
        </div>
      </div>
      {c.lastError && c.status === "error" && <div className="small" style={{ color: "var(--bad)" }}>{c.lastError}</div>}
      {c.needsReview > 0 && (
        <div className="card tint row">
          <span className="grow small">
            {c.needsReview} tool{c.needsReview === 1 ? " is" : "s are"} new or changed on the server and stay off until you approve:{" "}
            {c.tools
              .filter((t) => !t.approved)
              .map((t) => t.name)
              .join(", ")}
          </span>
          <Act className="btn sm" onClick={() => post(`/connections/${enc(c.id)}/approve`).then(refresh)}>
            Approve
          </Act>
        </div>
      )}
      {open && (
        <div className="stack">
          {c.tools.map((t) => (
            <div key={t.name} className="row" style={{ alignItems: "flex-start" }}>
              <div className="grow">
                <div className="mono small">
                  {t.name} {!t.approved && <span className="pill warn">not approved</span>}
                </div>
                <div className="muted small">{t.description || "No description."}</div>
              </div>
              <Seg value={t.mode} options={MODES} onChange={(mode) => void patch(`/connections/${enc(c.id)}`, { modes: { [t.name]: mode } }).then(refresh)} />
            </div>
          ))}
          <Field label="Where bots can use it">
            <select className="input" value={c.chatId ?? ""} onChange={(e) => void patch(`/connections/${enc(c.id)}`, { chatId: e.target.value || null }).then(refresh)}>
              <option value="">Every chat</option>
              {chats.data?.map((x) => (
                <option key={x.id} value={x.id}>
                  Only {x.title}
                </option>
              ))}
            </select>
          </Field>
        </div>
      )}
      <div className="row">
        <Act className="btn sm" onClick={reconnect}>
          <RotateCw /> {c.status === "needs_auth" ? "Sign in" : c.kind === "stdio" ? "Restart" : "Refresh"}
        </Act>
        <Act className="btn sm" onClick={() => patch(`/connections/${enc(c.id)}`, { enabled: !c.enabled }).then(refresh)}>
          {c.enabled ? "Turn off" : "Turn on"}
        </Act>
        <Act className="btn sm danger" confirm={`Remove ${c.name}? Its key or sign-in is deleted.`} onClick={() => del(`/connections/${enc(c.id)}`).then(refresh)}>
          Remove
        </Act>
      </div>
    </div>
  );
}

function AddConnection({ onClose, onAdded }: { onClose: () => void; onAdded: (name: string, authorizeUrl?: string) => void }) {
  const chats = useChats();
  const [where, setWhere] = useState<"remote" | "stdio">("remote");
  const [command, setCommand] = useState("");
  const [team, setTeam] = useState("");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [auth, setAuth] = useState<"none" | "bearer" | "oauth">("oauth");
  const [token, setToken] = useState("");
  return (
    <Modal title="Connect an MCP server" onClose={onClose}>
      <div className="stack">
        <Field label="Name" hint="Short, like github or linear. Its tools show up as mcp__name__tool.">
          <input className="input mono" value={name} onChange={(e) => setName(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_"))} placeholder="github" />
        </Field>
        <Field label="Where it runs">
          <Seg
            value={where}
            options={[
              { value: "remote", label: "At a URL" },
              { value: "stdio", label: "On a team's machine" },
            ]}
            onChange={setWhere}
          />
        </Field>
        {where === "stdio" && (
          <>
            <Field label="Command" hint="Starts inside the team's machine and talks over stdin/stdout. It gets no keys: connect a service that needs one by its URL.">
              <input className="input mono" value={command} onChange={(e) => setCommand(e.target.value)} placeholder="npx -y @modelcontextprotocol/server-memory" />
            </Field>
            <Field label="Team" hint="Its machine starts the server. You can open it to every chat afterwards.">
              <select className="input" value={team || chats.data?.[0]?.id || ""} onChange={(e) => setTeam(e.target.value)}>
                {chats.data?.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.title}
                  </option>
                ))}
              </select>
            </Field>
          </>
        )}
        {where === "remote" && (
          <>
            <Field label="Server URL">
              <input className="input mono" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://mcp.example.com/mcp" />
            </Field>
            <Field label="How it signs in">
              <Seg
                value={auth}
                options={[
                  { value: "oauth", label: "Sign in" },
                  { value: "bearer", label: "Key" },
                  { value: "none", label: "Nothing" },
                ]}
                onChange={setAuth}
              />
            </Field>
          </>
        )}
        {where === "remote" && auth === "bearer" && (
          <Field label="Key" hint="Stored encrypted on your server. Bots never see it.">
            <input className="input mono" type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} />
          </Field>
        )}
        <div className="row end">
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <Act
            className="btn primary"
            disabled={!name || (where === "remote" ? !url.trim() || (auth === "bearer" && !token.trim()) : !command.trim() || !(team || chats.data?.[0]?.id))}
            onClick={async () => {
              const r = await post<{ connection: Connection; authorizeUrl?: string }>(
                "/connections",
                where === "stdio" ? { name, command: command.trim(), chatId: team || chats.data?.[0]?.id } : { name, url: url.trim(), auth, token: auth === "bearer" ? token.trim() : undefined },
              );
              if (r.connection.status === "connected") toast(`${r.connection.name}: ${r.connection.tools.length} tools`);
              else if (r.connection.status === "error") toast(`Added, but ${where === "stdio" ? "it didn't start" : "can't connect"}: ${r.connection.lastError ?? "unknown error"}`);
              onAdded(r.connection.name, r.authorizeUrl);
            }}
          >
            Connect
          </Act>
        </div>
      </div>
    </Modal>
  );
}
