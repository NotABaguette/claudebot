"""NC1 Nextcloud client: path rules, WebDAV requests and error mapping (httpx.MockTransport, no server)."""

from __future__ import annotations

import httpx
import pytest

from desk.interfaces import (
    LibraryConflict,
    LibraryLocked,
    LibraryNotFound,
    LibraryPermissionDenied,
    PathOutsideFolder,
)
from desk.nc import credentials
from desk.nc.client import NextcloudClient, check_path, join_in_folder

MULTI = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" xmlns:nc="http://nextcloud.org/ns">
 <d:response><d:href>/remote.php/dav/files/bot/AI%20Workspace/</d:href>
  <d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype><d:getetag>"f1"</d:getetag>
   <oc:fileid>10</oc:fileid><oc:size>12</oc:size></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>
 </d:response>
 <d:response><d:href>/remote.php/dav/files/bot/AI%20Workspace/%D8%A8%D9%88%D8%AF%D8%AC%D9%87.xlsx</d:href>
  <d:propstat><d:prop><d:resourcetype/><d:getetag>"e2"</d:getetag><d:getcontentlength>12</d:getcontentlength>
   <d:getlastmodified>Sun, 13 Dec 2026 10:00:00 GMT</d:getlastmodified>
   <d:getcontenttype>application/vnd.openxmlformats-officedocument.spreadsheetml.sheet</d:getcontenttype>
   <oc:fileid>11</oc:fileid></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>
  <d:propstat><d:prop><nc:lock-owner/></d:prop><d:status>HTTP/1.1 404 Not Found</d:status></d:propstat>
 </d:response>
</d:multistatus>"""


def client(handler) -> NextcloudClient:
    return NextcloudClient("https://cloud.example", "bot", "app-pass", transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    "bad",
    ["relative", "/a/../b", "/a/./b", "/a//b", "/a\\b", "/a\x00b", "/a\u202eb", "/" + "x" * 256],
)
def test_check_path_refuses(bad: str) -> None:
    with pytest.raises(PathOutsideFolder):
        check_path(bad)


def test_join_in_folder_confines() -> None:
    assert join_in_folder("/AI Workspace", "/Budget/a.xlsx") == "/AI Workspace/Budget/a.xlsx"
    assert join_in_folder("/AI Workspace", None) == "/AI Workspace"
    assert join_in_folder("/", "x") == "/x"
    with pytest.raises(PathOutsideFolder):
        join_in_folder("/AI Workspace", "../secret")
    with pytest.raises(PathOutsideFolder):
        join_in_folder("/AI Workspace", "/a/../../b")


def test_list_parses_propfind_and_skips_self() -> None:
    seen = {}

    def h(req: httpx.Request) -> httpx.Response:
        seen["method"], seen["path"], seen["depth"] = (
            req.method,
            req.url.raw_path.decode(),
            req.headers["depth"],
        )
        seen["auth"] = req.headers["authorization"]
        return httpx.Response(207, content=MULTI)

    items = client(h).list("/AI Workspace")
    assert seen["method"] == "PROPFIND" and seen["depth"] == "1"
    assert seen["path"] == "/remote.php/dav/files/bot/AI%20Workspace"
    assert seen["auth"].startswith("Basic ")
    assert len(items) == 1
    s = items[0]
    assert s.path == "/AI Workspace/بودجه.xlsx" and s.etag == "e2" and s.size == 12 and s.nc_file_id == 11
    assert not s.is_folder and s.locked_by is None and s.modified_at.year == 2026


def test_upload_sends_if_match_and_if_none_match() -> None:
    sent: list[dict[str, str]] = []

    def h(req: httpx.Request) -> httpx.Response:
        if req.method == "PUT":
            sent.append(dict(req.headers))
            return httpx.Response(204)
        return httpx.Response(
            207, content=MULTI.replace("AI%20Workspace/</d:href>", "AI%20Workspace/x</d:href>")
        )

    c = client(h)
    c.upload("/a.txt", b"x", "abc")
    c.upload("/b.txt", b"x", None, create_only=True)
    assert sent[0]["if-match"] == '"abc"' and "if-none-match" not in sent[0]
    assert sent[1]["if-none-match"] == "*" and "if-match" not in sent[1]


@pytest.mark.parametrize(
    ("status", "exc"),
    [
        (404, LibraryNotFound),
        (412, LibraryConflict),
        (423, LibraryLocked),
        (401, LibraryPermissionDenied),
        (403, LibraryPermissionDenied),
    ],
)
def test_errors_are_typed(status: int, exc: type) -> None:
    with pytest.raises(exc):
        client(lambda req: httpx.Response(status)).stat("/x")


def test_download_cap() -> None:
    c = NextcloudClient(
        "https://cloud.example",
        "bot",
        "p",
        max_download=4,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"123456")),
    )
    with pytest.raises(Exception, match="too large"):
        c.download("/big.bin")


def test_rejects_url_with_credentials() -> None:
    with pytest.raises(ValueError):
        NextcloudClient("https://u:p@cloud.example", "bot", "p")


def test_settings_header_round_trip_and_repr_hides_password() -> None:
    s = credentials.NextcloudSettings("http://nc:8080", "bot", "secret-pass", "/AI Workspace")
    back = credentials.from_header(credentials.to_header(s))
    assert back == s
    assert "secret-pass" not in repr(back)
    assert credentials.from_header(None) is None
    with pytest.raises(ValueError):
        credentials.from_header("not base64 !")


def test_settings_from_env_reads_password_file(tmp_path) -> None:
    f = tmp_path / "pw"
    f.write_text("app-pass\n")
    s = credentials.from_env(
        {
            "DESK_NEXTCLOUD_URL": "http://nc",
            "DESK_NEXTCLOUD_USER": "u",
            "DESK_NEXTCLOUD_PASSWORD_FILE": str(f),
        }
    )
    assert s is not None and s.app_password == "app-pass" and s.root == "/"
    assert credentials.from_env({}) is None
