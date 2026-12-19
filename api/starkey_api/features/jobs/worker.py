"""Background worker: claims queued runs and executes them."""

from __future__ import annotations

from typing import Any

from .engine import run_worker


async def run(ctx: Any) -> None:
    await run_worker(ctx)
