"""Embeddings for the index, from an OpenAI-compatible /embeddings endpoint that Forge names per call.

Forge sends the team's embedding model (Settings -> Models, role "embedding") in the x-forge-embedding
header on the internal network, base64 JSON {"url", "model", "key"}; the Desk keeps it in memory for that
call only, like the Nextcloud password. Without the header the index is keyword-only.
"""

from __future__ import annotations

import base64
import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import httpx

HEADER = "x-forge-embedding"
BATCH = 32


@dataclass(frozen=True)
class EmbedSettings:
    url: str
    model: str
    key: str

    def __repr__(self) -> str:  # never print the key
        return f"EmbedSettings(url={self.url!r}, model={self.model!r})"


def from_header(value: str | None) -> EmbedSettings | None:
    if not value:
        return None
    try:
        d = json.loads(base64.b64decode(value, validate=True))
        url, model, key = str(d["url"]).rstrip("/"), str(d["model"]), str(d.get("key") or "")
    except (ValueError, KeyError, TypeError):
        raise ValueError("the embedding header is malformed") from None
    if not url.startswith(("http://", "https://")) or not model or len(model) > 200:
        raise ValueError("the embedding header is malformed")
    return EmbedSettings(url, model, key)


def to_header(s: EmbedSettings) -> str:
    return base64.b64encode(json.dumps({"url": s.url, "model": s.model, "key": s.key}).encode()).decode()


Embedder = Callable[[Sequence[str]], list[list[float]]]


def http_embedder(s: EmbedSettings, timeout: float = 60.0) -> Embedder:
    base = s.url if s.url.rstrip("/").split("/")[-1].startswith("v") else s.url + "/v1"

    def run(texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        with httpx.Client(timeout=timeout, follow_redirects=False) as c:
            for i in range(0, len(texts), BATCH):
                r = c.post(
                    base + "/embeddings",
                    headers={"authorization": f"Bearer {s.key}"} if s.key else {},
                    json={"model": s.model, "input": [t[:8000] for t in texts[i : i + BATCH]]},
                )
                r.raise_for_status()
                data = sorted(r.json()["data"], key=lambda d: d["index"])
                out += [[float(x) for x in d["embedding"]] for d in data]
        return out

    return run


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
