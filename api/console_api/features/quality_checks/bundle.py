"""Bundle provider 'quality_checks' (order 65): quality_checks/<fqn>__<name>.yaml. Cron is carried by schedules."""

from __future__ import annotations

import re
from typing import Any

import yaml

from ...core.bundles import ApplyResult, BundleFile, PlanItem
from . import service, templates

DOC_FIELDS = ("fqn", "name", "kind", "params", "sql", "trigger_on_write", "severity", "owner", "enabled")


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("_") or "check"


def _doc(row: dict[str, Any]) -> dict[str, Any]:
    doc = {k: row.get(k) for k in DOC_FIELDS if row.get(k) not in (None, "")}
    if row["kind"] not in templates.RAW_SQL_KINDS:
        doc.pop("sql", None)  # regenerated from params
    doc.setdefault("params", {})
    return doc


def dump(doc: dict[str, Any]) -> bytes:
    return yaml.safe_dump(doc, sort_keys=True, default_flow_style=False, allow_unicode=True).encode("utf-8")


class QualityChecksBundleProvider:
    id = "quality_checks"
    order = 65

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        wanted = None
        if isinstance(selection, dict) and isinstance(selection.get("quality_checks"), list):
            wanted = {str(x) for x in selection["quality_checks"]}
        rows = await ctx.db.fetch("SELECT * FROM quality_checks_checks ORDER BY fqn, name")
        files = []
        for r in rows:
            if wanted is not None and not ({r["name"], r["fqn"], f"{r['fqn']}:{r['name']}"} & wanted):
                continue
            files.append(BundleFile(f"quality_checks/{_slug(r['fqn'])}__{_slug(r['name'])}.yaml", dump(_doc(r))))
        return files

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        items: list[PlanItem] = []
        for path in sorted(files):
            if not (path.startswith("quality_checks/") and path.endswith(".yaml")):
                continue
            doc = yaml.safe_load(files[path]) or {}
            label = f"{doc.get('fqn', '?')}:{doc.get('name', path)}"
            iid = f"quality_checks:{label}"
            try:
                norm = service.normalize(doc)
            except templates.CheckSpecError as e:
                items.append(PlanItem(iid, "quality_checks", "check", label, "blocked", str(e), [str(e)], {}))
                continue
            label = f"{norm['fqn']}:{norm['name']}"
            iid = f"quality_checks:{label}"
            cur = await service.find(ctx, norm["fqn"], norm["name"])
            if cur is None:
                action, summary = "create", f"create check {label}"
            elif yaml.safe_load(dump(_doc(cur))) == yaml.safe_load(dump(_doc(norm))):
                action, summary = "noop", "unchanged"
            else:
                action, summary = "update", f"update check {label}"
            items.append(PlanItem(iid, "quality_checks", "check", label, action, summary, [], {"doc": doc}))
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        doc = dict(item.payload["doc"])
        try:
            if item.action == "create":
                await service.create(ctx, doc, created_by="bundle")
            elif item.action == "update":
                cur = await service.find(ctx, templates.canonical_fqn(doc["fqn"]), str(doc["name"]).strip())
                if cur is None:
                    return ApplyResult("failed", "check disappeared before apply")
                doc.pop("fqn", None)
                doc.pop("name", None)
                await service.update(ctx, cur["id"], doc)
            else:
                return ApplyResult("skipped", item.summary)
        except (templates.CheckSpecError, service.Conflict, service.NotFound) as e:
            return ApplyResult("failed", str(e))
        return ApplyResult("ok", item.summary)
