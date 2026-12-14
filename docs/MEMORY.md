# Memory and the file index

Forge has two kinds of memory. Both are new in Phase 2.

## Typed durable memory (`server/src/facts.ts`)

Facts are short entries, at most 500 characters each. They come in four kinds:

| kind | what it holds | extra fields |
|---|---|---|
| profile | who the user is: name, time zone, company, devices | none |
| behavior | standing rules and preferences ("keep updates short") | none |
| workstream | one per project: decisions and state changes | `subject` (the project, required), `date` (YYYY-MM-DD) |
| world | people, organisations and places | `subject` (the name, required), `entityType`: person, org, place or other |

**Scope and ACL.** Every fact has a scope and an owner:

- `user` is owned by a person. That is `owner` today, or `nc:<id>` for a Nextcloud user later.
- `team` is owned by a chat.
- `bot` is owned by one bot.

A bot reading memory sees:

- its person's user facts;
- its own team's facts;
- its own facts.

It never sees another team's or another bot's facts. It cannot change or forget those facts either: they come back as "no such fact". The owner's API sees everything.

Live-sheet chats (Nextcloud users in ONLYOFFICE) are isolated: they get no memory section and no memory tools.

**Writes.** Memory refuses:

- secrets, using the same patterns as `brain.ts` `findSecret`;
- dates that are not in YYYY-MM-DD form;
- workstream or world facts without a subject.

Writing the same text again under the same kind, subject and owner refreshes the existing fact instead of adding a copy. Each owner holds at most 2000 facts. Every write and forget is recorded in the audit log.

**Recall.** BM25 runs over each fact's subject, kind and text, so it works in Persian too. Recall also adds embeddings when the team has a custom model in the **embedding** role (Settings → Models, OpenAI-compatible `/embeddings`):

- Fact vectors are computed lazily and stored with the model's name.
- The keyword and embedding rankings are fused by reciprocal rank.
- If the endpoint fails, recall falls back to keyword results.

**Tools.** Bots get three tools, both in chat (`chatlane.ts` client tools) and in background runs (`forgetools.ts`):

- `memory_recall`
- `memory_write`
- `memory_forget`

The existing file memory (`memory` and `remember`) is unchanged.

**Injection.** `memorySection()` builds a compact section, cut at 3000 characters, containing:

- the profile and standing rules;
- each workstream's 5 latest decisions, with their dates;
- the people, organisations and places memory knows.

The section is wrapped in `<untrusted source="memory">`, and a planted closing tag is defanged. Where it goes:

- **Chat lane:** it rides with the learned-knowledge system note. That note is re-sent whenever it changes, which keeps the cached system prompt stable.
- **Background runs:** it goes into the lead's prompt (`RunSetup.memory`). Teammates use the tools.

**API** (owner only):

- `GET /memory/facts?kind=&scope=&owner=`
- `POST /memory/facts`
- `PATCH /memory/facts/:id`
- `DELETE /memory/facts/:id`

**Web:** Settings → Memory (`web/src/screens/MemorySettings.tsx`). You can view facts by kind, add, edit and forget them.

## Nextcloud file index (`office/desk/desk/index`, `server/src/fileindex.ts`)

The index lives in the Desk, in `DESK_INDEX_PATH`, by default `index.sqlite` next to the ledger. It walks the shared folder through the Desk's own account and root:

- **Incremental.** A file is re-read only when its ETag or mtime changed. Deleted files are dropped once a walk completes. Each refresh call re-reads at most `max_files` files.
- **Extraction** uses the Desk's readers:
  - xlsx: blocks of 40 rows per sheet, each line written as `B7: value`;
  - pdf: per page, visible text only (P1);
  - docx: by paragraph;
  - text files: by line.
- **Search** uses SQLite FTS5 BM25 with the unicode61 tokenizer. When Forge sends an embedding model, it is fused with cosine similarity (stored per model; a different model never mixes).
- **Citations.** Every hit carries `cite`, for example:
  - `/Finance/budget.xlsx, Budget!A2`
  - `/a.pdf, page 3`
  - `/notes.md, line 5`

  It also carries a structured `locator` and a snippet.
- **`office_search`** (MCP) still matches names, and by default (`content=true`) now adds `content_hits` and index status.
- **Forge's side:**
  - Forge refreshes the index every `FORGE_INDEX_INTERVAL_MIN` minutes (default 15; 0 turns it off), repeating while files are pending.
  - The embedding model is the one chosen in Settings → Memory. Otherwise it is the first team's embedding assignment.
  - The model travels per call in `x-forge-embedding`, which is base64 JSON {url, model, key}, on the internal network only. It goes only to the Desk URL, the same way as the Nextcloud password, and the Desk never stores it.
  - Routes: `GET /memory/index`, `POST /memory/index/refresh` and `PUT /memory/index/embedding`.
- **Desk routes**, behind the bearer gate:
  - `POST /api/v1/index/refresh`
  - `GET /api/v1/index/status`
  - `GET /api/v1/index/search`

## Not verified yet

- Against a real Nextcloud with a large folder (walk time, PROPFIND load).
- Against a real embedding endpoint. Tests use local mocks.
