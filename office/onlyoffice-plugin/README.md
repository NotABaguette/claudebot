# Forge in Nextcloud + ONLYOFFICE

Two ways to work with Forge's AI on office files, behind one domain (Nextcloud at `/`, ONLYOFFICE Docs at `/ds/`,
Forge at `/forge/`).

## 1. Delegated tasks (the main experience)

The owner gives a Forge team (for example "Bookkeeping") new information and a task. The team's ordinary
background run works on the team's folder in the shared office folder, and the owner watches and gets a delivery.

- **Folder.** The bundle mounts `/srv/forge-office/shared` into Forge (set `FORGE_OFFICE_SHARED_DIR` to that
  path) and into Nextcloud as the external storage "AI Workspace", one subfolder per team. When a team gets a
  task, its subfolder is mounted into the team's machine at `<memory root>/office` (`/mnt/memory/office` with the
  docker runtime). The run is told how to work: Python with openpyxl, LibreOffice headless to recalculate if
  installed, `pdftotext`/`pdftoppm` for PDFs (rendered pages can be read as images), work on copies, never delete
  or rename originals, keep `_forge_audit.log` in the folder, end with a JSON list of discrepancies.
- **Start.** Forge web app: Tasks (`/tasks`): pick the team, the folder and write the task. A Nextcloud top-bar
  link (or an external-site app entry) to `https://<domain>/forge/tasks` makes this one click from Nextcloud.
  (Starting a background run from a Forge chat keeps working as before; it just has no delivery card.)
- **Watching.** The task page streams the run's own live feed (`/runs/:id/stream`): which file, which range,
  what was found.
- **Delivery.** When the run ends: the team's summary, the discrepancies with source document and page, and every
  changed file, with a cell-by-cell before/after for `.xlsx`. Files are changed in place in the folder.
- **Undo all.** Before the run starts Forge copies the folder (`$FORGE_DATA_DIR/office/tasks/<run>/before`). Undo
  all puts each changed file back from that copy and moves files the task added out of the folder (kept with the
  task); a file somebody edited after the delivery is left alone and named.

Nextcloud's own version history: Nextcloud does not create versions for changes made directly on a local external
storage, so "AI Workspace" history comes from Forge's copy (Undo all) rather than from Nextcloud versions. If the
bundle wants Nextcloud versions too, mount the folder as a Nextcloud user/group folder and have changes written
through WebDAV; that is not done here.

Not in this round: a delegated run editing a file someone has open in ONLYOFFICE at that moment. ONLYOFFICE keeps
the open document in its own session, so a file changed underneath it is not merged; doing that needs a
server-side editor session (the Document Builder / a headless editor joining the co-editing session). Next step.

## 2. The in-sheet panel (`forge-ai/`)

An ONLYOFFICE plugin (right panel, spreadsheets only; English, Persian and Arabic, right-to-left for the last two).
Ask a question or delegate a task in the open sheet and watch the AI work: a step list (reading, writing, adding
formulas…), the editor following the range being worked on (untick "Follow the AI" to keep your own cursor),
the reply streaming, and a delivery card with the changed ranges (click to jump), changed cells highlighted until
dismissed, and Undo all.

Wiring:

```
plugin (in the ONLYOFFICE iframe, same origin)
  └─ WebSocket wss://<domain>/forge/livesheet/ws?doc=<documentId>&title=<title>   (Nextcloud cookies ride along)
       Forge: Origin must equal Host; cookies (minus Forge's own) → GET $NEXTCLOUD_INTERNAL_URL/ocs/v2.php/cloud/user
              with OCS-APIRequest: true; 200 + a user id = signed in (cached 60 s). Anything else: 401.
       Forge: one chat per Nextcloud user + document (ls_<hash>) with the "Forge AI" bot, on the owner's
              configured model provider (the same gateway as every Forge chat).
       Bot tools: sheet_list, sheet_used_range, sheet_read, sheet_write, sheet_set_formula, sheet_insert_rows,
              sheet_delete_rows, sheet_highlight. Each call → {type:"tool"} to the plugin → callCommand in the
              editor → {type:"result"} back (20 s timeout). Reads ≤ 5000 cells, writes ≤ 2000 cells, ≤ 500 rows.
              Before every write Forge reads the cells' prior values and formulas; Undo all restores in reverse.
```

Values and formulas travel as data (`Asc.scope`) and are set with `SetValue` / `SetFormula`; the panel never
evaluates anything it receives. Edits made through `callCommand` are ordinary edits in the co-editing session, so
every co-editor sees them live. In these chats the bot has only the sheet tools: no memory, web or connected
services, and the owner's learned memory is not shown to it.

## What the bundle must set

| Where | Setting | Value |
|---|---|---|
| Forge env | `FORGE_OFFICE_SHARED_DIR` | `/srv/forge-office/shared` (the same folder Nextcloud mounts as "AI Workspace") |
| Forge env | `NEXTCLOUD_INTERNAL_URL` | Nextcloud as Forge reaches it inside the bundle, e.g. `http://nextcloud` (no trailing slash) |
| Forge env | `FORGE_PUBLIC_URL` | `https://<domain>:8443` (the bundle serves Forge's web app on its own port: it uses absolute paths) |
| Caddy | `/livesheet/*` on the main host | proxy to Forge unchanged, WebSocket upgrades included, Host preserved |
| ONLYOFFICE | plugin | copied into the `sdkjs-plugins` mount under its GUID and autostarted (office/deploy/server/forge-office.sh) |
| plugin | `forge-ai/settings.js` | the bundle writes `window.FORGE_BASE = ""` (bridge at `<origin>/livesheet`) |
| Team machines | image | Python 3 + openpyxl, poppler-utils (`pdftotext`, `pdftoppm`); LibreOffice optional |

Nextcloud's session cookies must reach `/forge/` (they do by default: path `/`, same host).
