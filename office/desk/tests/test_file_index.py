"""The file index (incremental by ETag, citations, keyword + optional embeddings), its REST routes,
office_search with content hits, and live-editor sessions that stop the Office tools from writing over an
open document."""

from __future__ import annotations

import base64
import hashlib
import json

import pytest
from office_util import FakeLibrary, make_xlsx
from starlette.testclient import TestClient

from desk.api.app import create_app
from desk.index import embed, extract
from desk.index.store import FileIndex
from desk.ledger.ledger import Ledger
from desk.nc import credentials
from desk.pipeline.office import Office
from desk.pipeline.sessions import EditSessions

TOKEN = "desk-test-token"
SETTINGS = credentials.NextcloudSettings("http://nc.test", "bot", "app-pass", "/AI Workspace")
SECRET_KEY = "sk-embed-secret-123456"


def make_lib() -> FakeLibrary:
    lib = FakeLibrary()
    lib.mkdir("/AI Workspace")
    lib.mkdir("/AI Workspace/Finance")
    lib.upload(
        "/AI Workspace/Finance/budget.xlsx",
        make_xlsx([["Item", "Amount"], ["Rent", 1200], ["Internet", 90]]),
        None,
    )
    lib.upload(
        "/AI Workspace/notes.md", b"# Notes\n\nKickoff meeting\n\nThe warehouse lease ends in March.\n", None
    )
    lib.upload("/AI Workspace/fa.txt", "قرارداد اجاره دفتر مشهد".encode(), None)
    lib.upload("/AI Workspace/photo.png", b"\x89PNG", None)
    return lib


def office(lib: FakeLibrary, sessions: EditSessions | None = None) -> Office:
    return Office(lib, "/AI Workspace", Ledger(":memory:"), actor="test", sessions=sessions)


def fake_embedder(calls: list[list[str]] | None = None) -> embed.Embedder:
    """Two-dimensional 'meaning': housing words vs everything else."""

    def run(texts):
        if calls is not None:
            calls.append(list(texts))
        out = []
        for t in texts:
            t = t.lower()
            house = sum(w in t for w in ("rent", "lease", "tenancy", "اجاره"))
            out.append([float(house), 1.0])
        return out

    return run


def test_extract_cites_cells_lines_and_pages() -> None:
    chunks = extract.chunks_of("/b.xlsx", make_xlsx([["Item", "Amount"], ["Rent", 1200]]))
    assert chunks[0].locator == {"sheet": "Budget", "range": "1:2"}
    assert "A2: Rent" in chunks[0].text
    assert extract.cell_for(chunks[0].text, ["rent"]) == "A2"
    assert extract.cite("/b.xlsx", chunks[0].locator, "A2") == "/b.xlsx, Budget!A2"
    lines = extract.chunks_of("/n.md", b"a\n\nhello world\n")
    assert lines[0].locator == {"line": 1, "n": [1, 3]}
    assert extract.refine(lines[0].text, lines[0].locator, ["hello"])[0] == {"line": 3}
    assert extract.chunks_of("/x.png", b"...") == []
    assert extract.cite("/a.pdf", {"page": 3}) == "/a.pdf, page 3"


def test_refresh_is_incremental_and_drops_deleted_files() -> None:
    lib, idx = make_lib(), FileIndex()
    o = office(lib)
    first = idx.refresh(o)
    assert first["indexed"] == 3 and first["complete"] is True  # the png is not indexable
    again = idx.refresh(o)
    assert again["indexed"] == 0 and again["unchanged"] == 3
    lib.upload(
        "/AI Workspace/notes.md",
        b"The lease was renewed until 2028.\n",
        lib.files["/AI Workspace/notes.md"][1],
    )
    third = idx.refresh(o)
    assert third["indexed"] == 1 and third["unchanged"] == 2
    assert "2028" in idx.search("renewed")[0]["snippet"]
    del lib.files["/AI Workspace/fa.txt"]
    assert idx.refresh(o)["removed"] == 1
    assert idx.status()["files"] == 2


def test_budget_leaves_the_rest_for_the_next_call() -> None:
    lib, idx = make_lib(), FileIndex()
    one = idx.refresh(office(lib), max_files=1)
    assert one["indexed"] == 1 and one["pending"] == 2 and one["complete"] is False
    two = idx.refresh(office(lib), max_files=10)
    assert two["indexed"] == 2 and two["complete"] is True


def test_search_ranks_by_keyword_and_cites() -> None:
    lib, idx = make_lib(), FileIndex()
    idx.refresh(office(lib))
    hits = idx.search("rent amount")
    assert hits[0]["path"] == "/Finance/budget.xlsx"
    assert hits[0]["cite"] == "/Finance/budget.xlsx, Budget!A1" or hits[0]["locator"]["cell"] in (
        "A1",
        "A2",
        "B1",
    )
    rent = idx.search("rent")[0]
    assert rent["locator"]["cell"] == "A2" and rent["cite"] == "/Finance/budget.xlsx, Budget!A2"
    assert rent["match"] == "keyword"
    lease = idx.search("warehouse lease")[0]
    assert lease["cite"] == "/notes.md, line 5" and "[lease]" in lease["snippet"]
    assert idx.search("اجاره")[0]["path"] == "/fa.txt"
    assert idx.search("rent", path="/Finance")[0]["path"].startswith("/Finance/")
    assert idx.search("lease", path="/Finance") == []
    assert idx.search("  ") == []


def test_embeddings_add_matches_by_meaning_and_are_per_model() -> None:
    lib, idx = make_lib(), FileIndex()
    calls: list[list[str]] = []
    res = idx.refresh(office(lib), embedder=fake_embedder(calls), embed_model="emb-1")
    assert res["embedded"] == 3 and idx.status()["embeddings"] == {"emb-1": 3}
    # "tenancy" is in no file: keyword finds nothing, meaning finds the housing documents
    assert idx.search("tenancy") == []
    hits = idx.search("tenancy", embedder=fake_embedder(), embed_model="emb-1")
    assert hits and hits[0]["match"] == "meaning"
    assert {h["path"] for h in hits[:3]} >= {"/Finance/budget.xlsx", "/notes.md"}
    # a different model never mixes with these vectors
    assert idx.search("tenancy", embedder=fake_embedder(), embed_model="emb-2") == []
    # an unchanged index embeds nothing again
    calls.clear()
    assert idx.refresh(office(lib), embedder=fake_embedder(calls), embed_model="emb-1")["embedded"] == 0
    assert calls == []


def test_embedding_failure_keeps_keyword_search() -> None:
    lib, idx = make_lib(), FileIndex()

    def broken(_texts):
        raise RuntimeError("endpoint down")

    res = idx.refresh(office(lib), embedder=broken, embed_model="emb-1")
    assert res["embed_error"].startswith("embedding failed") and res["indexed"] == 3
    assert idx.search("rent")[0]["path"] == "/Finance/budget.xlsx"


def test_embed_header_round_trip_hides_the_key() -> None:
    s = embed.EmbedSettings("http://emb.test/v1", "emb-1", SECRET_KEY)
    assert embed.from_header(embed.to_header(s)) == s
    assert SECRET_KEY not in repr(s)
    with pytest.raises(ValueError):
        embed.from_header(base64.b64encode(b'{"url": "file:///x", "model": "m"}').decode())


# ---------------------------------------------------------------- API


@pytest.fixture
def api(tmp_path):
    lib = make_lib()
    seen: list[embed.EmbedSettings] = []

    def factory(s: embed.EmbedSettings) -> embed.Embedder:
        seen.append(s)
        return fake_embedder()

    hash_file = tmp_path / "token.sha256"
    hash_file.write_text(hashlib.sha256(TOKEN.encode()).hexdigest() + "\n")
    env = {"DESK_LEDGER_PATH": str(tmp_path / "ledger.sqlite"), "DESK_TOKEN_SHA256_FILE": str(hash_file)}
    app = create_app(env, client_factory=lambda _s: lib, embedder_factory=factory)
    with TestClient(app) as c:
        c.lib, c.seen = lib, seen  # type: ignore[attr-defined]
        yield c


def H(**extra: str) -> dict[str, str]:
    return {
        "authorization": f"Bearer {TOKEN}",
        "accept": "application/json, text/event-stream",
        credentials.HEADER: credentials.to_header(SETTINGS),
        "x-forge-actor": "run:r1 chat:c1",
        **extra,
    }


def mcp(c: TestClient, name: str, args: dict) -> dict:
    r = c.post(
        "/mcp",
        headers=H(),
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}},
    )
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_index_routes_and_office_search_content_hits(api: TestClient) -> None:
    assert api.post("/api/v1/index/refresh", json={}).status_code == 401
    eh = embed.to_header(embed.EmbedSettings("http://emb.test/v1", "emb-1", SECRET_KEY))
    r = api.post("/api/v1/index/refresh", headers=H(**{embed.HEADER: eh}), json={"max_files": 50})
    assert r.status_code == 200 and r.json()["indexed"] == 3 and r.json()["embedded"] == 3
    assert api.seen[0].model == "emb-1"
    st = api.get("/api/v1/index/status", headers=H()).json()
    assert st["files"] == 3 and st["last_refresh"]["indexed"] == 3
    assert SECRET_KEY not in json.dumps(st)
    s = api.get("/api/v1/index/search", headers=H(), params={"q": "rent"}).json()
    assert s["hits"][0]["cite"] == "/Finance/budget.xlsx, Budget!A2"
    out = mcp(api, "office_search", {"query": "lease"})
    body = out["structuredContent"]
    assert body["content_hits"][0]["cite"] == "/notes.md, line 5"
    assert body["index"]["files"] == 3
    names = mcp(api, "office_search", {"query": "budget", "content": False})["structuredContent"]
    assert "content_hits" not in names and names["results"][0]["path"] == "/Finance/budget.xlsx"


def test_open_session_blocks_tool_writes_but_not_the_editor_save(api: TestClient) -> None:
    path = "/notes.md"
    r = api.put(
        "/api/v1/coedit/sessions", headers=H(), json={"path": path, "open": True, "by": "Sara, Ada (AI)"}
    )
    assert r.json()["open"] == [{"path": path, "by": "Sara, Ada (AI)"}]
    refused = mcp(api, "office_write", {"path": path, "content": "agent text"})
    assert refused["isError"] is True and "file_locked" in refused["content"][0]["text"]
    raw = api.get("/api/v1/files/raw", headers=H(), params={"path": path})
    etag = raw.headers["etag"]
    assert raw.content.startswith(b"# Notes")
    saved = api.put(
        "/api/v1/files/raw", headers=H(**{"if-match": etag}), params={"path": path}, content=b"human edit"
    )
    assert saved.status_code == 200, saved.text
    stale = api.put("/api/v1/files/raw", headers=H(**{"if-match": etag}), params={"path": path}, content=b"x")
    assert stale.status_code == 412 and stale.json()["code"] == "file_changed_since_base"
    copy = api.put(
        "/api/v1/files/raw", headers=H(), params={"path": "/notes (conflict).md", "new": "1"}, content=b"x"
    )
    assert copy.status_code == 200
    queued = api.post(
        "/api/v1/files/op", headers=H(), json={"op": "write_text", "path": path, "content": "q"}
    )
    assert queued.status_code == 423
    api.put("/api/v1/coedit/sessions", headers=H(), json={"path": path, "open": False})
    ok = api.post(
        "/api/v1/files/op", headers=H(), json={"op": "write_text", "path": path, "content": "agent text"}
    )
    assert ok.status_code == 200, ok.text
    assert api.lib.files["/AI Workspace/notes.md"][0] == b"agent text"


def test_sessions_expire() -> None:
    s = EditSessions(ttl=-1)
    s.set("/a.docx", True, "x")
    assert s.who("/a.docx") is None and s.list() == []
