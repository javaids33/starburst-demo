"""Bundle provider 'freshness_sla' (order 66): SLAs keyed by fqn."""

from __future__ import annotations

import json
from typing import Any

from console_api.core.bundles import ApplyResult, BundleFile, PlanItem, dump_json

from .service import FIELDS, FreshnessSlaService, SlaError, normalize

PATH = "freshness_sla/slas.json"
SKIP = frozenset({"noop", "blocked", "conflict"})
KEYS = tuple(k for k in FIELDS if k != "fqn")


def _out(r: dict[str, Any]) -> dict[str, Any]:
    return {k: r.get(k) for k in FIELDS}


class FreshnessSlaBundleProvider:
    id = "freshness_sla"
    order = 66

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        rows = await FreshnessSlaService(ctx).list_slas()
        return [BundleFile(PATH, dump_json([_out(r) for r in rows]))]

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        raw = files.get(PATH)
        if raw is None:
            return []
        try:
            want = json.loads(raw.decode("utf-8") if isinstance(raw, bytes | bytearray) else raw)
            if not isinstance(want, list):
                raise ValueError("must be a JSON list")
        except ValueError as e:
            return [PlanItem("freshness_sla:invalid", self.id, "file", PATH, "blocked", f"invalid bundle file: {e}")]
        live = {r["fqn"]: _out(r) for r in await FreshnessSlaService(ctx).list_slas()}
        items: list[PlanItem] = []
        for w in want:
            try:
                n = normalize(dict(w))
            except (SlaError, AttributeError, TypeError, ValueError) as e:
                items.append(PlanItem(f"sla:{w.get('fqn') if isinstance(w, dict) else '?'}", self.id, "sla",
                                      str(w.get("fqn") if isinstance(w, dict) else "?"), "blocked", str(e)))
                continue
            payload = {k: n.get(k) for k in FIELDS}
            if payload["deadline_time"] is not None:
                payload["deadline_time"] = payload["deadline_time"].strftime("%H:%M:%S")
            cur = live.get(n["fqn"])
            if cur is not None and cur.get("deadline_time") is not None:
                cur = {**cur, "deadline_time": cur["deadline_time"]}
            if cur is None:
                action, summary = "create", f"create {n['kind']} SLA on {n['fqn']}"
            elif cur != payload:
                action, summary = "update", f"update SLA on {n['fqn']}"
            else:
                action, summary = "noop", f"SLA on {n['fqn']} unchanged"
            items.append(PlanItem(f"sla:{n['fqn']}", self.id, "sla", n["fqn"], action, summary, payload=payload))
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        if item.action in SKIP:
            return ApplyResult(status="skipped", message=item.summary)
        svc = FreshnessSlaService(ctx)
        p = item.payload
        try:
            cur = await svc.get_sla_by_fqn(p["fqn"])
            if cur is None:
                await svc.create_sla(p)
            else:
                await svc.update_sla(int(cur["id"]), {k: p.get(k) for k in KEYS})
        except SlaError as e:
            return ApplyResult(status="failed", message=str(e))
        return ApplyResult(status="ok", message=item.summary)
