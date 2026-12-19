"""Tiny webhook sink: POST /hook/{channel} stores the last 500 messages (memory + jsonl)."""
from __future__ import annotations

import json
import os
import time
from collections import deque
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request

MAX_MESSAGES = 500
DATA_DIR = Path(os.environ.get("SINK_DATA_DIR", "/data"))
LOG_FILE = DATA_DIR / "messages.jsonl"

app = FastAPI(title="starkey webhook sink")
messages: deque[dict[str, Any]] = deque(maxlen=MAX_MESSAGES)
_seq = 0


def _load() -> None:
    global _seq
    try:
        for line in LOG_FILE.read_text(encoding="utf-8").splitlines()[-MAX_MESSAGES:]:
            m = json.loads(line)
            messages.append(m)
            _seq = max(_seq, int(m.get("id", 0)))
    except (OSError, ValueError):
        pass


def _persist(m: dict[str, Any]) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(m) + "\n")
    except OSError:
        pass


_load()


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "count": len(messages)}


@app.post("/hook/{channel}")
async def hook(channel: str, request: Request) -> dict[str, Any]:
    global _seq
    raw = await request.body()
    try:
        body: Any = json.loads(raw) if raw else None
    except ValueError:
        body = raw.decode("utf-8", "replace")
    _seq += 1
    m = {
        "id": _seq,
        "channel": channel,
        "received_at": time.time(),
        "headers": {k: v for k, v in request.headers.items() if k.lower() not in ("authorization", "cookie")},
        "body": body,
    }
    messages.append(m)
    _persist(m)
    return {"ok": True, "id": _seq}


@app.get("/messages")
def list_messages(channel: str | None = None) -> dict[str, Any]:
    items = [m for m in messages if channel is None or m["channel"] == channel]
    return {"items": items, "total": len(items)}


@app.delete("/messages")
def clear_messages() -> dict[str, Any]:
    n = len(messages)
    messages.clear()
    try:
        LOG_FILE.write_text("", encoding="utf-8")
    except OSError:
        pass
    return {"ok": True, "deleted": n}
