"""Background worker: drives running dag runs every 2s (or when a job run finishes)."""

from __future__ import annotations

from typing import Any

from .engine import run_worker


async def run(ctx: Any) -> None:
    await run_worker(ctx)
