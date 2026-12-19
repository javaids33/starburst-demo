"""Bundle provider 'business_logic' (order 60): assets/<fqname>.sql + assets/<fqname>.meta.json."""

from __future__ import annotations

import json
from typing import Any

from ...core.bundles import ApplyResult, BundleFile, PlanItem, dump_json, strip_tail
from . import service

PREFIX = "business_logic/assets/"


def _meta(a: dict[str, Any]) -> dict[str, Any]:
    meta: dict[str, Any] = {"kind": a["kind"], "fqname": a["fqname"], "deployed": a.get("deployed_version") is not None}
    if a.get("owner"):
        meta["owner"] = a["owner"]
    if a.get("description"):
        meta["description"] = strip_tail(a["description"])
    return meta


def _sql_bytes(sql: str) -> bytes:
    return (sql.strip().replace("\r\n", "\n") + "\n").encode("utf-8")


def _same(cur: dict[str, Any], doc: dict[str, Any]) -> bool:
    meta = doc["meta"]
    return (
        cur["kind"] == meta["kind"]
        and cur["sql"].strip() == doc["sql"].strip()
        and (cur.get("owner") or None) == (meta.get("owner") or None)
        and (strip_tail(cur.get("description")) or None) == (meta.get("description") or None)
        and (cur.get("deployed_version") is not None) == bool(meta.get("deployed"))
    )


class BusinessLogicBundleProvider:
    id = "business_logic"
    order = 60

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        names = None
        if isinstance(selection, dict) and isinstance(selection.get("business_logic"), list):
            names = set(selection["business_logic"])
        rows = await ctx.db.fetch("SELECT * FROM business_logic_assets ORDER BY fqname")
        files: list[BundleFile] = []
        for a in rows:
            if names is not None and a["fqname"] not in names:
                continue
            files.append(BundleFile(f"{PREFIX}{a['fqname']}.sql", _sql_bytes(a["sql"])))
            files.append(BundleFile(f"{PREFIX}{a['fqname']}.meta.json", dump_json(_meta(a))))
        return files

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        items: list[PlanItem] = []
        for path in sorted(files):
            if not (path.startswith(PREFIX) and path.endswith(".meta.json")):
                continue
            name = path[len(PREFIX):-len(".meta.json")]
            sql_path = f"{PREFIX}{name}.sql"
            try:
                meta = json.loads(files[path])
                if sql_path not in files:
                    raise service.BlError(f"missing {sql_path}")
                kind = str(meta.get("kind"))
                meta["fqname"] = service.normalize_fqname(kind, str(meta.get("fqname") or name))
                sql = service.check_sql(kind, files[sql_path].decode("utf-8"))
                catalog = meta["fqname"].split(".")[0]
                if kind == "routine" and meta.get("deployed") and catalog not in service.ROUTINE_CATALOGS:
                    raise service.BlError("routines can only be deployed in the memory catalog")
            except (service.BlError, ValueError) as e:
                items.append(PlanItem(
                    f"business_logic:{name}", "business_logic", "asset", name, "blocked", str(e), [str(e)], {}))
                continue
            doc = {"meta": meta, "sql": sql}
            cur = await service.get_asset(ctx.db, meta["fqname"])
            if cur is None:
                action, summary = "create", f"create {kind} {meta['fqname']}"
            elif cur["kind"] != kind:
                action, summary = "conflict", f"{meta['fqname']} exists as a {cur['kind']}"
            elif _same(cur, doc):
                action, summary = "noop", "unchanged"
            else:
                action, summary = "update", f"update {kind} {meta['fqname']}"
            items.append(PlanItem(f"business_logic:{meta['fqname']}", "business_logic", kind, meta["fqname"],
                                  action, summary, [], {"doc": doc}))
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        if item.action not in ("create", "update"):
            return ApplyResult("skipped", item.summary)
        meta, sql = item.payload["doc"]["meta"], item.payload["doc"]["sql"]
        try:
            if item.action == "create":
                a = await service.create_asset(
                    ctx, {**meta, "sql": sql}, "bundle", note="bundle import")
            else:
                a = await service.update_asset(
                    ctx, meta["fqname"],
                    {"sql": sql, "owner": meta.get("owner"), "description": meta.get("description"),
                     "note": "bundle import"},
                    "bundle")
            stmts: list[str] = []
            if meta.get("deployed") and a["kind"] != "snippet":
                a = await service.deploy_asset(ctx, a)
                stmts.append(service.statement(a))
        except (service.BlError, service.BadRequest, service.Conflict, service.NotFound,
                service.ValidationFailed) as e:
            return ApplyResult("failed", str(e))
        except Exception as e:  # TrinoQueryError and friends
            return ApplyResult("failed", str(e))
        return ApplyResult("ok", item.summary, stmts)
