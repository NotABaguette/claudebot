"""Shared helpers for the L1 tests (in-process fake gateway, deterministic config)."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Awaitable
from typing import Any

import pytest

from desk.interfaces import StepSpec
from desk.llm.client import GatewayClient, GatewayConfig
from desk.llm.fake_gateway import FakeGateway
from desk.types import ModelAlias

FAMILIES = {"fast": "qwen", "build": "glm", "deep": "kimi", "check": "qwen", "vlm": "qwen"}

INVOICE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "total": {"type": "string", "pattern": "^[0-9]+$"},
        "supplier": {"type": "string", "minLength": 1},
    },
    "required": ["total", "supplier"],
    "additionalProperties": False,
}

STEP = StepSpec(
    name="extract_invoice",
    ladder=(ModelAlias.fast, ModelAlias.build),
    schema=INVOICE_SCHEMA,
    system="Extract the invoice total and supplier name from the input. Reply in JSON.",
    prompt_version="extract_invoice@1",
)


def make_config(**kw: Any) -> GatewayConfig:
    base: dict[str, Any] = {
        "base_url": "http://fake.internal/v1",
        "allowed_hosts": ("fake.internal",),
        "alias_families": FAMILIES,
        "backoff_base_s": 0.0,
        "timeout_s": 2.0,
        "max_tokens": 512,
    }
    base.update(kw)
    return GatewayConfig(**base)


class Sleeps(list[float]):
    async def __call__(self, s: float) -> None:
        self.append(s)


def make_client(gw: FakeGateway, sleeps: Sleeps | None = None, **kw: Any) -> GatewayClient:
    return GatewayClient(
        make_config(**kw), transport=gw.transport(), sleep=sleeps if sleeps is not None else Sleeps()
    )


def arun[T](coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


def require_local_bind() -> None:
    """Skip (with the reason) where binding a local port is not permitted, e.g. in a sandbox."""
    try:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.close()
    except PermissionError as e:  # pragma: no cover - environment dependent
        pytest.skip(f"local port binding not permitted here: {e}")
