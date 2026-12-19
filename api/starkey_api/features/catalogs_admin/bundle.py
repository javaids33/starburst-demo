"""Bundle provider 'catalogs' (order 10): catalogs/<name>.json. Secrets are never exported: they appear as
{"$secret_ref": "catalogs.<name>.<key>"} and are listed in needs_secrets; import stores them via store_secret()."""

from __future__ import annotations

import json
from typing import Any

from ...core.bundles import ApplyResult, BundleFile, PlanItem, dump_json
from .service import CatalogError, CatalogsAdminService


def _exported_props(name: str, stored: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in sorted(stored.items()):
        out[k] = {"$secret_ref": f"catalogs.{name}.{k}"} if isinstance(v, dict) else v
    return out


class CatalogsBundleProvider:
    id = "catalogs"
    order = 10

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        names = None
        if isinstance(selection, dict) and isinstance(selection.get("catalogs"), list):
            names = set(selection["catalogs"])
        rows = await ctx.db.fetch(
            "SELECT c.name, c.connector, v.properties FROM catalogs_admin_catalogs c "
            "JOIN catalogs_admin_versions v ON v.name = c.name AND v.version = c.current_version "
            "WHERE c.managed ORDER BY c.name")
        files = []
        for r in rows:
            if names is not None and r["name"] not in names:
                continue
            doc = {"name": r["name"], "connector": r["connector"],
                   "properties": _exported_props(r["name"], r["properties"])}
            files.append(BundleFile(f"catalogs/{r['name']}.json", dump_json(doc)))
        return files

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        svc = CatalogsAdminService(ctx)
        items = []
        for path in sorted(files):
            if not path.startswith("catalogs/") or not path.endswith(".json"):
                continue
            doc = json.loads(files[path])
            name = doc["name"]
            refs = sorted(v["$secret_ref"] for v in doc.get("properties", {}).values()
                          if isinstance(v, dict) and "$secret_ref" in v)
            missing = [r for r in refs if not await svc.has_secret_ref(r)]
            try:
                cur = await svc.get_definition(name)
            except CatalogError:
                cur = None
            if cur is None:
                action, summary = "create", f"create catalog {name} ({doc['connector']})"
            else:
                cur_props = {k: v for k, v in cur["properties"].items() if v != "****"}
                new_props = {k: v for k, v in doc.get("properties", {}).items() if not isinstance(v, dict)}
                same = cur["connector"] == doc["connector"] and cur_props == new_props and not refs
                action, summary = ("noop", "unchanged") if same else ("update", f"update catalog {name}")
            items.append(PlanItem(item_id=f"catalogs:{name}", provider="catalogs", kind="catalog", name=name,
                                  action=action, summary=summary, payload=doc, needs_secrets=missing))
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        svc = CatalogsAdminService(ctx)
        doc = item.payload
        try:
            try:
                await svc.get_definition(doc["name"])
                await svc.update(doc["name"], doc.get("properties", {}), "bundle_import", "bundle import")
            except CatalogError as e:
                if e.status != 404:
                    raise
                await svc.create(doc["name"], doc["connector"], doc.get("properties", {}), "bundle_import",
                                 "bundle import")
        except CatalogError as e:
            return ApplyResult("failed", str(e))
        return ApplyResult("ok", f"catalog {doc['name']} applied", [])
