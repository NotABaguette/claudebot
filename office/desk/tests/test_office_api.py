"""Desk API: the bearer gate, the Office MCP tools over streamable HTTP, and the Nextcloud settings header."""

from __future__ import annotations

import hashlib
import json

import pytest
from office_util import FakeLibrary, make_xlsx
from starlette.testclient import TestClient

from desk.api.app import create_app
from desk.nc import credentials

TOKEN = "desk-test-token"
SETTINGS = credentials.NextcloudSettings("http://nc.test", "bot", "app-pass", "/AI Workspace")


@pytest.fixture
def lib() -> FakeLibrary:
    lib = FakeLibrary()
    lib.mkdir("/AI Workspace")
    lib.upload("/AI Workspace/budget.xlsx", make_xlsx([["Item", "Amount"], ["Rent", 1200]]), None)
    return lib


@pytest.fixture
def client(lib: FakeLibrary, tmp_path):
    seen: list[credentials.NextcloudSettings] = []

    def factory(s: credentials.NextcloudSettings) -> FakeLibrary:
        seen.append(s)
        return lib

    hash_file = tmp_path / "token.sha256"
    hash_file.write_text(hashlib.sha256(TOKEN.encode()).hexdigest() + "\n")
    env = {"DESK_LEDGER_PATH": str(tmp_path / "ledger.sqlite"), "DESK_TOKEN_SHA256_FILE": str(hash_file)}
    with TestClient(create_app(env, client_factory=factory)) as c:
        c.seen = seen  # type: ignore[attr-defined]
        yield c


def headers(**extra: str) -> dict[str, str]:
    return {
        "authorization": f"Bearer {TOKEN}",
        "accept": "application/json, text/event-stream",
        credentials.HEADER: credentials.to_header(SETTINGS),
        "x-forge-actor": "run:r9 chat:team1",
        **extra,
    }


def rpc(c: TestClient, method: str, params: dict, h: dict | None = None):
    r = c.post(
        "/mcp", headers=h or headers(), json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    )
    return r


def call(c: TestClient, name: str, args: dict) -> dict:
    r = rpc(c, "tools/call", {"name": name, "arguments": args})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_gate(client: TestClient, tmp_path) -> None:
    assert client.get("/api/v1/health").json()["ok"] is True
    assert rpc(client, "tools/list", {}, {"accept": "application/json, text/event-stream"}).status_code == 401
    assert rpc(client, "tools/list", {}, headers(authorization="Bearer wrong")).status_code == 401
    assert client.get("/api/v1/ledger").status_code == 401


def test_no_hash_configured_refuses(tmp_path) -> None:
    with TestClient(create_app({"DESK_LEDGER_PATH": str(tmp_path / "l.sqlite")})) as c:
        assert c.post("/mcp", headers=headers(), json={}).status_code == 503


def test_tools_list_annotations(client: TestClient) -> None:
    tools = {t["name"]: t for t in rpc(client, "tools/list", {}).json()["result"]["tools"]}
    read_only = {n for n, t in tools.items() if t["annotations"]["readOnlyHint"]}
    assert read_only == {
        "office_list",
        "office_search",
        "office_info",
        "office_read",
        "office_convert",
        "office_history",
    }
    assert set(tools) - read_only == {
        "office_xlsx_edit",
        "office_write",
        "office_create",
        "office_create_folder",
    }


def test_edit_through_mcp_records_actor(client: TestClient, lib: FakeLibrary) -> None:
    read = call(client, "office_read", {"path": "/budget.xlsx"})["structuredContent"]
    assert {"cell": "B2", "value": "1200", "type": "number"} in read["cells"]
    out = call(
        client,
        "office_xlsx_edit",
        {
            "path": "/budget.xlsx",
            "edits": [{"sheet": "Budget", "cell": "B2", "value": 1500}],
            "expected_etag": read["etag"],
        },
    )
    assert out["isError"] is False and out["structuredContent"]["checks_passed"] is True
    assert client.seen[-1] == SETTINGS  # type: ignore[attr-defined]
    led = client.get("/api/v1/ledger", headers={"authorization": f"Bearer {TOKEN}"}).json()
    assert led["intact"] is True
    assert (
        led["entries"][0]["actor"] == "run:r9 chat:team1"
        and led["entries"][0]["path"] == "/AI Workspace/budget.xlsx"
    )


def test_errors_come_back_as_tool_errors(client: TestClient) -> None:
    out = call(client, "office_read", {"path": "/../etc/passwd"})
    assert out["isError"] is True and "invalid_library_path" in json.dumps(out["content"])
    out = call(client, "office_read", {"path": "/missing.txt"})
    assert out["isError"] is True and "unknown_file" in json.dumps(out["content"])


def test_without_settings_explains(client: TestClient) -> None:
    h = headers()
    del h[credentials.HEADER]
    r = rpc(client, "tools/call", {"name": "office_list", "arguments": {}}, h)
    assert r.json()["result"]["isError"] is True and "Settings" in json.dumps(r.json()["result"]["content"])
