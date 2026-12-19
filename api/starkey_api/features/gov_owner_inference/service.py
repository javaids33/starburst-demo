"""Writer aggregation and owner/team suggestion rules for gov_owner_inference.

Rules (see docs/features/gov_owner_inference.md):
- Only completed write events count: state FINISHED with an output_table. Service accounts are skipped.
- A table with no table-level owner contact gets an owner suggestion: its top writer over the last 90 days,
  confidence = that writer's share of the window's writes.
- The team suggestion is teams.team_of_user(top writer), else the first group the writer ran with.
- Suggestions go through gov_tags.add_suggestion(source='inferred'), which suppresses recently rejected values.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from starkey_api.core import watermark
from starkey_api.core.sqlsafe import split_fqn

log = logging.getLogger("starkey.gov_owner_inference")

CONSUMER = "gov_owner_inference"
WINDOW_DAYS = 90
BATCH_LIMIT = 500


class InvalidFqn(ValueError):
    pass


def canonical_fqn(raw: str) -> str:
    """Lowercase, unquoted, dot-joined 1-4 part name (the core.sqlsafe.fqn form). Raises InvalidFqn."""
    try:
        parts = split_fqn((raw or "").strip())
    except ValueError as e:
        raise InvalidFqn(str(e)) from e
    if not parts or any(not p or any(c.isspace() for c in p) for p in parts):
        raise InvalidFqn(f"invalid fqn: {raw!r}")
    return ".".join(p.lower() for p in parts)


class OwnerInferenceService:
    def __init__(self, ctx: Any):
        self.ctx = ctx

    @property
    def db(self) -> Any:
        return self.ctx.db

    # ------------------------------------------------------------ reads

    async def writers(self, fqn: str) -> list[dict[str, Any]]:
        fqn = canonical_fqn(fqn)
        return await self.db.fetch(
            "SELECT fqn, user_name, writes, last_write_at, last_groups "
            "FROM gov_owner_inference_writers WHERE fqn = %s ORDER BY writes DESC, user_name",
            fqn,
        )

    async def service_accounts(self) -> set[str]:
        rows = await self.db.fetch("SELECT user_name FROM gov_owner_inference_service_accounts")
        return {r["user_name"] for r in rows}

    async def list_service_accounts(self) -> list[dict[str, Any]]:
        return await self.db.fetch(
            "SELECT user_name, note, created_by, created_at "
            "FROM gov_owner_inference_service_accounts ORDER BY user_name"
        )

    async def get_service_account(self, user_name: str) -> dict[str, Any] | None:
        return await self.db.fetchrow(
            "SELECT user_name, note, created_by, created_at FROM gov_owner_inference_service_accounts "
            "WHERE user_name = %s",
            user_name,
        )

    # ------------------------------------------------------------ service accounts (admin)

    async def upsert_service_account(self, user_name: str, note: str, actor: str) -> dict[str, Any]:
        await self.db.execute(
            "INSERT INTO gov_owner_inference_service_accounts (user_name, note, created_by) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_name) DO UPDATE SET note = EXCLUDED.note",
            user_name,
            note,
            actor,
        )
        return await self.get_service_account(user_name) or {"user_name": user_name, "note": note}

    async def update_service_account(self, user_name: str, note: str) -> dict[str, Any] | None:
        n = await self.db.execute(
            "UPDATE gov_owner_inference_service_accounts SET note = %s WHERE user_name = %s", note, user_name
        )
        if not n:
            return None
        return await self.get_service_account(user_name)

    async def delete_service_account(self, user_name: str) -> bool:
        return bool(
            await self.db.execute("DELETE FROM gov_owner_inference_service_accounts WHERE user_name = %s", user_name)
        )

    # ------------------------------------------------------------ writer consumer

    async def consume(self) -> int:
        """Read one batch of completed events past the watermark and fold writes into the writers table.

        Returns the number of events read. The watermark advances only on a clean exit of the batch.
        """
        async with watermark.batch(self.ctx, CONSUMER, limit=BATCH_LIMIT) as rows:
            if not rows:
                return 0
            skip = await self.service_accounts()
            agg: dict[tuple[str, str], dict[str, Any]] = {}
            for r in rows:
                if r.get("state") != "FINISHED":
                    continue
                fqn_val = r.get("output_table")
                user = r.get("user_name")
                if not fqn_val or not user or user in skip:
                    continue
                ts: datetime | None = r.get("end_time") or r.get("create_time")
                if ts is None:
                    continue
                key = (str(fqn_val), str(user))
                cur = agg.get(key)
                if cur is None:
                    cur = agg[key] = {"writes": 0, "last_write_at": ts, "last_groups": []}
                cur["writes"] += 1
                if ts >= cur["last_write_at"]:
                    cur["last_write_at"] = ts
                    cur["last_groups"] = list(r.get("groups") or [])
            for (fqn_val, user), v in agg.items():
                await self.db.execute(
                    "INSERT INTO gov_owner_inference_writers (fqn, user_name, writes, last_write_at, last_groups) "
                    "VALUES (%s, %s, %s, %s, %s) "
                    "ON CONFLICT (fqn, user_name) DO UPDATE SET "
                    "writes = gov_owner_inference_writers.writes + EXCLUDED.writes, "
                    "last_groups = CASE WHEN EXCLUDED.last_write_at >= gov_owner_inference_writers.last_write_at "
                    "THEN EXCLUDED.last_groups ELSE gov_owner_inference_writers.last_groups END, "
                    "last_write_at = GREATEST(gov_owner_inference_writers.last_write_at, EXCLUDED.last_write_at)",
                    fqn_val,
                    user,
                    v["writes"],
                    v["last_write_at"],
                    v["last_groups"],
                )
            return len(rows)

    # ------------------------------------------------------------ suggestions

    async def suggest(self) -> dict[str, int]:
        """Queue owner/team suggestions for tables with no table-level owner contact. Returns counts."""
        out = {"tables": 0, "owner": 0, "team": 0}
        gov = self.ctx.registry.service("gov_tags")
        if gov is None:
            log.warning("gov_owner_inference: gov_tags service unavailable; no suggestions queued")
            return out
        rows = await self.db.fetch(
            "SELECT w.fqn, w.user_name, w.writes, w.last_groups FROM gov_owner_inference_writers w "
            "LEFT JOIN gov_tags_contacts c ON c.fqn = w.fqn "
            "WHERE w.last_write_at >= now() - make_interval(days => %s) "
            "AND (c.owner IS NULL OR c.owner = '') "
            "ORDER BY w.fqn, w.writes DESC, w.user_name",
            WINDOW_DAYS,
        )
        by_fqn: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            by_fqn.setdefault(r["fqn"], []).append(r)
        for fqn_val, writers in by_fqn.items():
            total = sum(int(w["writes"]) for w in writers)
            if total <= 0:
                continue
            top = writers[0]
            share = round(int(top["writes"]) / total, 4)
            out["tables"] += 1
            rationale = f"{top['writes']} of {total} writes in the last {WINDOW_DAYS} days"
            sid = await gov.add_suggestion(fqn_val, "contact.owner", top["user_name"], "inferred", share, rationale)
            if sid is not None:
                out["owner"] += 1
            team = await self._team_for(top["user_name"], list(top["last_groups"] or []))
            if team:
                sid = await gov.add_suggestion(fqn_val, "contact.team", team, "inferred", share, rationale)
                if sid is not None:
                    out["team"] += 1
        return out

    async def _team_for(self, user: str, groups: list[str]) -> str | None:
        teams = self.ctx.registry.service("teams")
        if teams is not None:
            team = await teams.team_of_user(user)
            if team:
                return team
        return groups[0] if groups else None


async def process_once(ctx: Any) -> dict[str, int]:
    """One pass: drain the writer consumer, then queue suggestions. Used by the worker and POST /run."""
    svc = OwnerInferenceService(ctx)
    consumed = 0
    while True:
        n = await svc.consume()
        consumed += n
        if n < BATCH_LIMIT:
            break
    sugg = await svc.suggest()
    return {"consumed": consumed, **sugg}
