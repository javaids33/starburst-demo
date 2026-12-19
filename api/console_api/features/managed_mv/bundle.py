"""Bundle provider 'managed_mv' (order 45): managed_mv/<catalog.schema.name>.yaml."""

from __future__ import annotations

from typing import Any

import yaml

from ...core.bundles import ApplyResult, BundleFile, PlanItem, strip_tail
from . import service

FIELDS = ("refresh_mode", "incremental_key", "owner", "team", "description", "keep_versions")


def _doc(d: dict[str, Any]) -> dict[str, Any]:
    doc: dict[str, Any] = {"fqn": service.view_fqn(d), "definition_sql": d["definition_sql"]}
    for f in FIELDS:
        v = d.get(f)
        if v not in (None, ""):
            doc[f] = strip_tail(v) if f == "description" else v
    return doc


def dump(doc: dict[str, Any]) -> bytes:
    return yaml.safe_dump(doc, sort_keys=True, default_flow_style=False, allow_unicode=True).encode("utf-8")


def _spec(doc: dict[str, Any]) -> dict[str, Any]:
    parts = str(doc.get("fqn") or "").split(".")
    if len(parts) != 3:
        raise service.MvError(f"bad fqn {doc.get('fqn')!r}")
    spec = {k: doc[k] for k in ("definition_sql", *FIELDS) if k in doc}
    spec.update(catalog=parts[0], schema_name=parts[1], name=parts[2])
    return spec


class ManagedMvBundleProvider:
    id = "managed_mv"
    order = 45

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        names = None
        if isinstance(selection, dict) and isinstance(selection.get("managed_mv"), list):
            names = set(selection["managed_mv"])
        rows = await ctx.db.fetch("SELECT * FROM managed_mv_defs ORDER BY catalog, schema_name, name")
        return [
            BundleFile(f"managed_mv/{service.view_fqn(d)}.yaml", dump(_doc(d)))
            for d in rows if names is None or service.view_fqn(d) in names
        ]

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        items: list[PlanItem] = []
        for path in sorted(files):
            if not (path.startswith("managed_mv/") and path.endswith(".yaml")):
                continue
            doc = yaml.safe_load(files[path]) or {}
            doc.setdefault("fqn", path[len("managed_mv/"):-5])
            name = str(doc["fqn"])
            try:
                spec = _spec(doc)
                service.normalize_spec(spec)
                service._check_mode({**spec, "refresh_mode": spec.get("refresh_mode", "replace")})
            except service.MvError as e:
                items.append(PlanItem(f"managed_mv:{name}", "managed_mv", "mv", name, "blocked", str(e), [str(e)], {}))
                continue
            cur = await service.get_def(ctx.db, name)
            if cur is None:
                action, summary = "create", f"create managed MV {name} (run a refresh to build it)"
            elif yaml.safe_load(dump(_doc(cur))) == yaml.safe_load(dump(doc)):
                action, summary = "noop", "unchanged"
            else:
                action, summary = "update", f"update managed MV {name}"
            items.append(PlanItem(f"managed_mv:{name}", "managed_mv", "mv", name, action, summary, [], {"doc": doc}))
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        spec = _spec(item.payload["doc"])
        try:
            if item.action == "create":
                await service.create_mv(ctx, spec, created_by="bundle")
            elif item.action == "update":
                await service.update_mv(ctx, item.name, spec)
            else:
                return ApplyResult("skipped", item.summary)
        except (service.MvError, service.Conflict, service.NotFound) as e:
            return ApplyResult("failed", str(e))
        return ApplyResult("ok", item.summary)
