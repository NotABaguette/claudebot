"""The Office slice against a real Nextcloud (WebDAV + OCS), through the Desk API's MCP endpoint.

Runs when NEXTCLOUD_TEST_URL, NEXTCLOUD_TEST_USER and NEXTCLOUD_TEST_PASSWORD_FILE (an app password in a
file) are set, e.g. against office/dev/compose.nextcloud.yaml or a throwaway local install. Everything it
creates lives under a fresh /forge-desk-test-<random> folder.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path

import pytest
from office_util import make_xlsx
from starlette.testclient import TestClient

from desk.api.app import create_app
from desk.nc import credentials
from desk.nc.client import NextcloudClient

pytestmark = [
    pytest.mark.container,
    pytest.mark.skipif(not os.environ.get("NEXTCLOUD_TEST_URL"), reason="NEXTCLOUD_TEST_URL not set"),
]

TOKEN = "live-test-token"


@pytest.fixture(scope="module")
def nc() -> tuple[NextcloudClient, credentials.NextcloudSettings]:
    url, user = os.environ["NEXTCLOUD_TEST_URL"], os.environ["NEXTCLOUD_TEST_USER"]
    pw = Path(os.environ["NEXTCLOUD_TEST_PASSWORD_FILE"]).read_text().strip()
    root = f"/forge-desk-test-{secrets.token_hex(4)}"
    c = NextcloudClient(url, user, pw)
    c.mkdir(root)
    c.upload(
        root + "/budget.xlsx", make_xlsx([["Item", "Amount"], ["Rent", 1200], ["Total", "=SUM(B2:B2)"]]), None
    )
    return c, credentials.NextcloudSettings(url, user, pw, root)


def test_bot_edits_a_nextcloud_workbook_through_mcp(nc, tmp_path) -> None:
    client, settings = nc
    env = {
        "DESK_LEDGER_PATH": str(tmp_path / "ledger.sqlite"),
        "DESK_TOKEN_SHA256": hashlib.sha256(TOKEN.encode()).hexdigest(),
    }
    h = {
        "authorization": f"Bearer {TOKEN}",
        "accept": "application/json, text/event-stream",
        credentials.HEADER: credentials.to_header(settings),
        "x-forge-actor": "run:live chat:live",
    }

    def call(name: str, args: dict) -> dict:
        r = c.post(
            "/mcp",
            headers=h,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            },
        )
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res["isError"] is False, res
        return res["structuredContent"]

    with TestClient(create_app(env)) as c:
        listing = call("office_list", {"path": "/"})
        assert [i["path"] for i in listing["items"]] == ["/budget.xlsx"]
        before = call("office_read", {"path": "/budget.xlsx"})
        out = call(
            "office_xlsx_edit",
            {
                "path": "/budget.xlsx",
                "edits": [{"sheet": "Budget", "cell": "B2", "value": 1450}],
                "expected_etag": before["etag"],
            },
        )
        assert out["checks_passed"] is True and out["etag"] != before["etag"]
        after = {x["cell"]: x for x in call("office_read", {"path": "/budget.xlsx"})["cells"]}
        assert after["B2"]["value"] == "1450" and after["B3"]["formula"] == "=SUM(B2:B2)"
        call("office_create", {"path": "/report.docx", "text": "گزارش\nDone"})
        assert call("office_read", {"path": "/report.docx"})["text"] == "گزارش\nDone"
        assert call("office_convert", {"path": "/budget.xlsx", "to": "csv"})["content"].startswith(
            "Item,Amount"
        )
        # the old etag is stale now: Nextcloud's If-Match refuses
        r = c.post(
            "/mcp",
            headers=h,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "office_xlsx_edit",
                    "arguments": {
                        "path": "/budget.xlsx",
                        "edits": [{"sheet": "Budget", "cell": "B2", "value": 1}],
                        "expected_etag": before["etag"],
                    },
                },
            },
        )
        assert r.json()["result"]["isError"] is True
        hist = call("office_history", {})["entries"]
        assert [e["tool"] for e in hist] == ["office_create", "office_xlsx_edit"]
        assert hist[1]["actor"] == "run:live chat:live"
    # Nextcloud kept the previous version
    assert len(client.versions(settings.root + "/budget.xlsx")) >= 1
