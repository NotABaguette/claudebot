# Live co-editing (ONLYOFFICE Docs)

People and bots edit the same Nextcloud document live. The editor is ONLYOFFICE Docs. Collabora would sit behind the same `EditorAdapter` in `server/src/coedit.ts`, but only ONLYOFFICE is implemented. This bridge lives next to the existing live-sheet bridge (`livesheet.ts`, the Forge AI plugin inside ONLYOFFICE) and adds Forge-opened sessions, saves and the agents' queue.

## How a session works

1. **Open.** Someone presses **Open in editor** on a task's changed file, or goes to `/app/editor?path=/Team/file.xlsx`.
   - Forge reads the file's ETag through the Desk.
   - It starts a session, or joins the file's open one. A session has one ONLYOFFICE document key, so everyone co-edits the same document: `coEditing: fast`.
   - It tells the Desk the file is open.
   - It returns the editor config signed with the JWT secret. The config's file URL and callback URL point at Forge, and each carries a per-session HMAC.
2. **Presence.** ONLYOFFICE's status-1 callbacks list who is in the document. The editor screen shows "Editing now: …".
3. **Save.** ONLYOFFICE sends status 2 when the last editor leaves and status 6 on a force-save. Forge then:
   - checks the URL HMAC, the JWT (in the body, or `Authorization: Bearer`) and the document key;
   - downloads the result from ONLYOFFICE's configured origins only. A public URL is rewritten to the internal one.
   - writes it to Nextcloud through the Desk (`PUT /api/v1/files/raw`) as a **new version**, with **If-Match** on the session's ETag;
   - records the author ("editor:Sara, Ada (AI)") in the Desk ledger and in Forge's audit log.
4. **Conflict.** Suppose the file changed outside the session, so If-Match fails. Forge overwrites nothing:
   - The editor's result is saved next to the file as `name (edited YYYY-MM-DD HHMM).ext`.
   - The session is marked `conflict`.
5. **Close.** Status 2 or 4 closes the session, releases the file in the Desk, and runs the agents' queue.

## Agents never overwrite people: the approach chosen is the queue

- While a file is open, the Desk's Office tools refuse to change it with `file_locked` (`desk/pipeline/sessions.py`, checked in `Office._finish`). Only the editor's own save writes then.
- A bot uses `office_queue_edit` instead. That tool exists in chat and in background runs.
  - If the file is open, the change is **queued**.
  - When the editors close it, the queue is applied in order.
  - If the file is not open, the change is applied at once with the same checks.
- Each queued change carries the ETag the bot read the file at.
  - **Workbook cells:** if the file changed meanwhile, every target cell must still hold the `prior` value the bot saw. Otherwise the change becomes a **conflict**: it is not applied, and a "Review: …" task is created in the bot's team.
  - **Whole-file text:** any change in between is a conflict, because whole-file text can't be merged.
- When an agent opens the editor itself (`POST /coedit/open` with `botId`), its config turns on **track changes**, and its user is named "<Bot> (AI)". Its edits arrive as suggestions people accept or reject. Human configs keep track changes off by default.

Why the queue rather than tracked changes for everything: tracked changes need an agent driving a live editor, which needs a browser or a plugin per session. The queue works for every bot tool and every file type the Desk edits, and it guarantees no silent overwrite.

## Configuration

| setting | where | example |
|---|---|---|
| ONLYOFFICE as browsers reach it | `FORGE_ONLYOFFICE_URL` or Settings → Live editor | `https://office.example.com/ds` |
| ONLYOFFICE as Forge reaches it | `FORGE_ONLYOFFICE_INTERNAL_URL` or Settings | `http://127.0.0.1:8088` |
| Forge as ONLYOFFICE reaches it | `FORGE_COEDIT_CALLBACK_URL` or Settings | `http://172.31.252.4:8789` (relay) |
| JWT secret | **Settings → Live editor only**, sealed in the vault (`DATA_DIR/office/onlyoffice.json`) | same as ONLYOFFICE's `JWT_SECRET` |

- **Development:** `office/dev/compose.yaml` (`--profile coedit`, image `onlyoffice/documentserver:8.2`). Put `ONLYOFFICE_JWT_SECRET` in `.env`.
- **Production (Forge Office bundle): nothing to set.** `forge-office.sh install` wires it:
  - `compose.yaml` sets the three URLs on forge-server: `https://<host>/ds`, `http://127.0.0.1:8088` (Forge is on the host network, so it uses ONLYOFFICE's loopback port rather than the service name) and `http://172.31.252.4:8789`.
  - `coedit-relay` (Caddy, `caddy/Caddyfile.coedit`) sits on ONLYOFFICE's private network at 172.31.252.4. It forwards only `GET /coedit/file/<sid>` and `POST /coedit/callback/<sid>` to Forge's unix socket (`FORGE_COEDIT_SOCKET`), which answers only those two routes too (`coeditOnly`).
  - ONLYOFFICE's request filter allows Nextcloud (.2) and the relay (.4) only. The gateway (.1) is never allowed.
  - The JWT secret is generated once into `/etc/forge-office/office.env`, set in ONLYOFFICE and the Nextcloud connector, and handed to Forge in a one-shot seed file (`/srv/forge/config/office-seed.env`, 600). Forge seals it in its vault at startup and deletes the file (`server/src/seed.ts`). Re-runs and updates use the same value.

## Routes

- `GET`/`PUT /settings/office/editor`. The secret is never returned.
- `POST /coedit/open`, with `{ path, botId?, mode? }`.
- `GET /coedit/sessions?path=` and `GET /coedit/queue?path=`.
- Public, called by ONLYOFFICE: `GET /coedit/file/:sid?t=` and `POST /coedit/callback/:sid?t=`.
- Desk: `/api/v1/coedit/sessions`, `/api/v1/files/{stat,raw,op}`.

## Not verified yet

- **A real ONLYOFFICE Docs and Nextcloud:**
  - the editor loading in the web app;
  - the exact callback payloads of the deployed version;
  - force-save timing;
  - the request-filter change in production.

  Tests mock ONLYOFFICE and the Desk (`server/test/coedit.test.ts`). The Desk side is tested against a fake library (`office/desk/tests/test_file_index.py`).
- **Presence names for people signed in through Nextcloud.** Forge's app opens the editor as "Owner" until per-user sign-in exists.
