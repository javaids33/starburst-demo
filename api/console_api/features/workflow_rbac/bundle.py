"""Bundle provider 'workflow_rbac' (order 16): the 'permissions' part of promotion bundles."""

from __future__ import annotations

import json
from typing import Any

from ...core.bundles import ApplyResult, BundleFile, PlanItem, dump_json
from .service import RbacError, WorkflowRbacService

PATH = "workflow_rbac/grants.json"


def _out(g: dict[str, Any]) -> dict[str, Any]:
    return {
        "team": g["team"],
        "catalog": g["catalog"],
        "schema_name": g["schema_name"],
        "allow_write": bool(g["allow_write"]),
    }


class WorkflowRbacBundleProvider:
    id = "workflow_rbac"
    order = 16

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        rows = await WorkflowRbacService(ctx).list_grants()
        return [BundleFile(PATH, dump_json([_out(g) for g in rows]))]

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        raw = files.get(PATH)
        if raw is None:
            return []
        try:
            want = json.loads(raw.decode("utf-8") if isinstance(raw, bytes | bytearray) else raw)
            if not isinstance(want, list) or not all(isinstance(x, dict) for x in want):
                raise ValueError("must be a JSON list of objects")
        except (ValueError, UnicodeDecodeError) as e:
            return [PlanItem("grant:invalid", self.id, "file", "grants", "blocked", f"invalid {PATH}: {e}")]
        live = {(g["team"], g["catalog"], g["schema_name"]): bool(g["allow_write"])
                for g in await WorkflowRbacService(ctx).list_grants()}
        items: list[PlanItem] = []
        for g in want:
            p = {
                "team": str(g.get("team") or ""),
                "catalog": str(g.get("catalog") or "").lower(),
                "schema_name": str(g.get("schema_name") or "").lower(),
                "allow_write": bool(g.get("allow_write", True)),
            }
            name = f"{p['team']}/{p['catalog']}.{p['schema_name']}"
            iid = f"grant:{name}"
            if not (p["team"] and p["catalog"] and p["schema_name"]):
                items.append(PlanItem(iid, self.id, "grant", name, "blocked", "grant needs team, catalog, schema_name"))
                continue
            key = (p["team"], p["catalog"], p["schema_name"])
            if key not in live:
                action, summary = "create", f"grant {p['team']} {'write' if p['allow_write'] else 'read'} on {name}"
            elif live[key] != p["allow_write"]:
                action, summary = "update", f"set allow_write={p['allow_write']} for {name}"
            else:
                action, summary = "noop", f"grant {name} unchanged"
            items.append(PlanItem(iid, self.id, "grant", name, action, summary, payload=p))
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        if item.action in ("noop", "blocked", "conflict"):
            return ApplyResult(status="skipped", message=item.summary)
        p = item.payload
        try:
            await WorkflowRbacService(ctx).upsert_grant(p["team"], p["catalog"], p["schema_name"], p["allow_write"])
        except RbacError as e:
            return ApplyResult(status="failed", message=str(e))
        return ApplyResult(status="ok", message=item.summary)
