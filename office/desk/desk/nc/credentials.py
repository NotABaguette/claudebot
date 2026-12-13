"""Where the Desk gets its Nextcloud account.

In production Forge holds the app password sealed in its vault (Settings -> Office -> Nextcloud, stored
as DATA_DIR/office/nextcloud.json with the password AES-256-GCM sealed). Forge's MCP proxy opens it per
call and sends it to the Desk on the internal network in the ``x-forge-nextcloud`` header (base64 JSON),
next to the connection's bearer token. The Desk keeps it in memory for that request only and never
writes it anywhere; team machines never see it.

For development and tests the Desk can instead read DESK_NEXTCLOUD_URL, DESK_NEXTCLOUD_USER,
DESK_NEXTCLOUD_ROOT and DESK_NEXTCLOUD_PASSWORD_FILE (a mode-600 file holding only the app password).
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from desk.nc.client import check_path

HEADER = "x-forge-nextcloud"
MAX_HEADER = 8192


@dataclass(frozen=True)
class NextcloudSettings:
    url: str
    user: str
    app_password: str = field(repr=False)
    root: str = "/"

    def __post_init__(self) -> None:
        if not self.url.startswith(("http://", "https://")):
            raise ValueError("Nextcloud URL must be http(s)")
        if not self.user or not self.app_password:
            raise ValueError("Nextcloud user and app password are required")
        object.__setattr__(self, "root", check_path(self.root or "/"))


def from_header(value: str | None) -> NextcloudSettings | None:
    """The settings Forge sent, or None when absent. Raises ValueError when present but malformed."""
    if not value:
        return None
    if len(value) > MAX_HEADER:
        raise ValueError("Nextcloud settings header too large")
    try:
        raw = json.loads(base64.b64decode(value, validate=True))
    except (binascii.Error, ValueError) as e:
        raise ValueError("malformed Nextcloud settings header") from e
    if not isinstance(raw, dict):
        raise ValueError("malformed Nextcloud settings header")
    return NextcloudSettings(
        url=str(raw.get("url", "")),
        user=str(raw.get("user", "")),
        app_password=str(raw.get("password", "")),
        root=str(raw.get("root") or "/"),
    )


def to_header(s: NextcloudSettings) -> str:
    """The header value for ``s`` (Forge builds the same in TypeScript; used by tests)."""
    body = {"url": s.url, "user": s.user, "password": s.app_password, "root": s.root}
    return base64.b64encode(json.dumps(body).encode()).decode()


def from_env(env: Mapping[str, str] | None = None) -> NextcloudSettings | None:
    """Development settings from the environment, or None when DESK_NEXTCLOUD_URL is unset."""
    e = os.environ if env is None else env
    url = e.get("DESK_NEXTCLOUD_URL")
    if not url:
        return None
    pw_file = e.get("DESK_NEXTCLOUD_PASSWORD_FILE")
    if not pw_file:
        raise ValueError("DESK_NEXTCLOUD_PASSWORD_FILE is required with DESK_NEXTCLOUD_URL")
    return NextcloudSettings(
        url=url,
        user=e.get("DESK_NEXTCLOUD_USER", ""),
        app_password=Path(pw_file).read_text().strip(),
        root=e.get("DESK_NEXTCLOUD_ROOT", "/"),
    )
