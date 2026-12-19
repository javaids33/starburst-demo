"""Delivery worker: claims due outbox rows, sends them, retries with exponential backoff, 5 attempts then dead."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from . import delivery
from .delivery import DeliveryError
from .service import NotifyService

log = logging.getLogger("console.notify")

MAX_ATTEMPTS = 5
POLL_S = 1.0
BATCH = 25
LEASE_S = 60

CLAIM_SQL = (
    "UPDATE notify_outbox SET next_attempt_at = now() + make_interval(secs => %s) WHERE id IN ("
    "  SELECT id FROM notify_outbox WHERE status IN ('pending', 'failed') AND next_attempt_at <= now() "
    "  ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED) RETURNING *"
)


async def _inapp(svc: NotifyService, row: dict[str, Any], channel: dict[str, Any] | None) -> None:
    p = row["payload"] or {}
    users: list[tuple[str, str | None]] = []
    team = channel["team"] if channel else None
    configured = (channel["config"] or {}).get("recipients") if channel else None
    if not row.get("recipient") and not (team or configured):
        raise DeliveryError("no inbox recipient")
    if row.get("recipient"):
        users.append((row["recipient"], team))
    if channel is not None:
        for u in (channel["config"] or {}).get("recipients") or []:
            users.append((u, team))
        if team:
            teams = svc.ctx.registry.service("teams")
            if teams is None:
                raise DeliveryError("teams service unavailable")
            for m in await teams.members(team):
                users.append((m["user_name"], team))
    since = row.get("created_at")
    for user, t in dict.fromkeys(users):
        # the owner's direct row and the team channel row may reach the same person: one inbox item is enough
        if since is not None and await svc.db.fetchval(
            "SELECT 1 FROM notify_inbox WHERE user_name = %s AND title = %s AND body = %s AND created_at >= %s LIMIT 1",
            user,
            p.get("title", ""),
            p.get("body", ""),
            since,
        ):
            continue
        await svc.add_inbox(user, p.get("title", ""), p.get("body", ""), p.get("link"), p.get("severity", "info"), t)


async def deliver_row(svc: NotifyService, row: dict[str, Any], client: httpx.AsyncClient | None = None) -> None:
    """Send one outbox row. Raises DeliveryError (or any exception) on failure."""
    s = svc.ctx.settings
    channel = None
    if row.get("channel_id") is not None:
        channel = await svc.db.fetchrow("SELECT * FROM notify_channels WHERE id = %s", row["channel_id"])
        if channel is None:
            raise DeliveryError("channel was deleted")
        if not channel["enabled"]:
            raise DeliveryError("channel is disabled")
    elif not row.get("recipient"):
        raise DeliveryError("channel was deleted")
    ctype = channel["type"] if channel else "inapp"
    payload = row["payload"] or {}
    cfg = (channel["config"] if channel else {}) or {}
    if ctype in ("webhook", "slack"):
        await delivery.send_http(
            ctype, payload, cfg, secret=s.secret_key, allowlist=s.webhook_allowlist_list, client=client
        )
    elif ctype == "email":
        rcpts = list(cfg.get("recipients") or [])
        if row.get("recipient") and "@" in row["recipient"]:
            rcpts.append(row["recipient"])
        await delivery.send_email(payload, list(dict.fromkeys(rcpts)), host=s.smtp_host, port=s.smtp_port)
    else:
        await _inapp(svc, row, channel)


async def _finish(svc: NotifyService, row: dict[str, Any], error: str | None) -> None:
    attempts = int(row["attempts"]) + 1
    if error is None:
        await svc.db.execute(
            "UPDATE notify_outbox SET status='sent', attempts=%s, sent_at=now(), last_error=NULL WHERE id=%s",
            attempts,
            row["id"],
        )
    elif attempts >= MAX_ATTEMPTS:
        await svc.db.execute(
            "UPDATE notify_outbox SET status='dead', attempts=%s, last_error=%s WHERE id=%s", attempts, error, row["id"]
        )
    else:
        await svc.db.execute(
            "UPDATE notify_outbox SET status='failed', attempts=%s, last_error=%s, "
            "next_attempt_at = now() + make_interval(secs => %s) WHERE id=%s",
            attempts,
            error,
            delivery.backoff_seconds(attempts),
            row["id"],
        )


async def process_due(ctx: Any, client: httpx.AsyncClient | None = None, limit: int = BATCH) -> int:
    """Deliver every due row once. Never raises; returns the number of rows attempted."""
    svc = NotifyService(ctx)
    try:
        rows = await ctx.db.fetch(CLAIM_SQL, LEASE_S, limit)
    except Exception:
        log.exception("notify: claiming outbox rows failed")
        return 0
    for row in rows:
        try:
            await deliver_row(svc, row, client)
            err = None
        except asyncio.CancelledError:
            raise
        except Exception as e:
            err = delivery.clean_error(e)
        try:
            await _finish(svc, row, err)
        except Exception:
            log.exception("notify: recording outcome of outbox %s failed", row.get("id"))
    return len(rows)


async def run(ctx: Any) -> None:
    async with httpx.AsyncClient(timeout=delivery.HTTP_TIMEOUT_S) as client:
        while True:
            n = 0
            try:
                n = await process_due(ctx, client)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("notify: delivery loop error")
            if n < BATCH:
                await asyncio.sleep(POLL_S)
