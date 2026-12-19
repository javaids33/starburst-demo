"""Bundle provider 'schedules' (order 55): schedules reference their target by NAME."""

from __future__ import annotations

import inspect
import json
import re
from typing import Any

from starkey_api.core.bundles import ApplyResult, BundleFile, PlanItem, dump_json

from . import service

FIELDS = ("name", "target_type", "target_name", "params", "cron", "timezone", "enabled", "misfire_policy",
          "max_concurrent", "failure_limit", "owner")
RESOLVER_SERVICE = {"job": "jobs", "dag": "dags", "mv": "managed_mv", "check": "quality_checks", "repl": "repl_jobs"}


def _file_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name) or "schedule"


def _doc(row: dict[str, Any]) -> dict[str, Any]:
    return {k: row.get(k) for k in FIELDS}


class SchedulesBundleProvider:
    id = "schedules"
    order = 55

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        names = None
        if isinstance(selection, dict):
            names = selection.get("schedules") or selection.get("names")
        rows = await ctx.db.fetch("SELECT * FROM schedules_schedules ORDER BY name")
        files = []
        for r in rows:
            if names is not None and r["name"] not in names:
                continue
            files.append(BundleFile(f"schedules/{_file_name(r['name'])}.json", dump_json(_doc(r))))
        return files

    async def _resolve_target_id(self, ctx: Any, doc: dict[str, Any]) -> str | None:
        row = await ctx.db.fetchrow(
            "SELECT target_id FROM schedules_schedules WHERE target_type = %s AND target_name = %s LIMIT 1",
            doc["target_type"], doc["target_name"],
        )
        if row:
            return row["target_id"]
        svc = ctx.registry.get("service", RESOLVER_SERVICE.get(doc["target_type"], ""))
        fn = getattr(svc, "resolve_target", None)
        if fn is None:
            return None
        res = fn(doc["target_type"], doc["target_name"])
        res = await res if inspect.isawaitable(res) else res
        return str(res) if res is not None else None

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        items = []
        for path in sorted(files):
            if not path.startswith("schedules/") or not path.endswith(".json"):
                continue
            doc = json.loads(files[path])
            live = await ctx.db.fetchrow("SELECT * FROM schedules_schedules WHERE name = %s", doc["name"])
            payload = {k: doc.get(k) for k in FIELDS}
            warnings: list[str] = []
            if live is None:
                tid = await self._resolve_target_id(ctx, doc)
                if tid is None:
                    items.append(PlanItem(f"schedules:{doc['name']}", "schedules", "schedule", doc["name"], "blocked",
                                          f"target {doc['target_type']} {doc.get('target_name')!r} not found",
                                          payload=payload))
                    continue
                payload["target_id"] = tid
                items.append(PlanItem(f"schedules:{doc['name']}", "schedules", "schedule", doc["name"], "create",
                                      f"create schedule {doc['cron']} -> {doc['target_type']}:{doc.get('target_name')}",
                                      warnings, payload))
                continue
            payload["target_id"] = live["target_id"]
            same = all(_doc(live).get(k) == doc.get(k) for k in FIELDS if k != "owner")
            items.append(PlanItem(f"schedules:{doc['name']}", "schedules", "schedule", doc["name"],
                                  "noop" if same else "update", "" if same else "update schedule", warnings, payload))
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        p = item.payload
        try:
            await service.upsert_for_target(
                ctx, p["target_type"], p["target_id"], p["cron"], name=p["name"], target_name=p.get("target_name"),
                params=p.get("params"), timezone=p.get("timezone"), enabled=p.get("enabled"),
                misfire_policy=p.get("misfire_policy"), max_concurrent=p.get("max_concurrent"),
                failure_limit=p.get("failure_limit"), owner=p.get("owner"),
            )
        except Exception as e:
            return ApplyResult("failed", str(e))
        return ApplyResult("ok", f"schedule {p['name']} applied")
