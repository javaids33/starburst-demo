"""bundle_provider 'gov_tags_export' (order 70): tags and contacts travel in promotion bundles."""

from __future__ import annotations

from typing import Any

from console_api.core.bundles import ApplyResult, BundleFile, PlanItem, dump_json

from .service import (
    BUNDLE_ACTOR,
    ParseError,
    RowPlan,
    ServiceUnavailable,
    apply_plan,
    canonical_fqn,
    export_rows,
    gov_tags_service,
    normalize_row,
    parse_document,
    plan_row,
)

PROVIDER_ID = "gov_tags_export"
PROVIDER_ORDER = 70
BUNDLE_PATH = f"{PROVIDER_ID}/tags.json"


def _selection_fqns(selection: Any) -> set[str] | None:
    """None exports everything; otherwise an {fqns: [...]} dict or a plain list of fqns."""
    if selection is None:
        return None
    if isinstance(selection, dict):
        raw = selection.get("fqns")
    elif isinstance(selection, (list, tuple, set)):
        raw = selection
    else:
        raw = getattr(selection, "fqns", None)
    if raw is None:
        return None
    out: set[str] = set()
    for item in raw:
        try:
            out.add(canonical_fqn(item))
        except ValueError:
            continue
    return out


class GovTagsExportProvider:
    id = PROVIDER_ID
    order = PROVIDER_ORDER

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        rows = await export_rows(ctx, _selection_fqns(selection))
        return [BundleFile(path=BUNDLE_PATH, content=dump_json(rows))]

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        try:
            svc = gov_tags_service(ctx)
        except ServiceUnavailable as e:
            return [
                PlanItem(
                    item_id=PROVIDER_ID,
                    provider=PROVIDER_ID,
                    kind="file",
                    name=PROVIDER_ID,
                    action="blocked",
                    warnings=[str(e)],
                )
            ]
        items: list[PlanItem] = []
        for path in sorted(files):
            if not path.startswith(f"{PROVIDER_ID}/"):
                continue
            fmt = "csv" if path.endswith(".csv") else "yaml"  # bundle JSON is valid YAML
            try:
                candidates = parse_document(fmt, files[path])
            except ParseError as e:
                items.append(
                    PlanItem(
                        item_id=path, provider=PROVIDER_ID, kind="file", name=path, action="blocked", warnings=[str(e)]
                    )
                )
                continue
            for line, raw in candidates:
                row, problem = normalize_row(raw)
                if row is None:
                    items.append(
                        PlanItem(
                            item_id=f"{path}:{line}",
                            provider=PROVIDER_ID,
                            kind="row",
                            name=f"{path}:{line}",
                            action="blocked",
                            warnings=[f"line {line}: {problem}"],
                        )
                    )
                    continue
                plan = await plan_row(svc, row, overwrite=False)
                action = "noop" if not plan.changed else ("update" if plan.existed else "create")
                items.append(
                    PlanItem(
                        item_id=plan.fqn,
                        provider=PROVIDER_ID,
                        kind="gov_tags",
                        name=plan.fqn,
                        action=action,  # type: ignore[arg-type]
                        summary=_summary(plan),
                        warnings=[f"manual value kept: {p}" for p in plan.protected],
                        payload={"fqn": plan.fqn, "contacts": plan.contact_changes, "tags": plan.tag_changes},
                    )
                )
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        if item.action in ("noop", "blocked"):
            return ApplyResult(status="skipped", message=item.summary or item.action)
        try:
            svc = gov_tags_service(ctx)
            payload = item.payload
            plan = RowPlan(
                fqn=payload["fqn"],
                existed=item.action == "update",
                contact_changes=dict(payload.get("contacts") or {}),
                tag_changes=dict(payload.get("tags") or {}),
            )
            await apply_plan(svc, plan, actor=BUNDLE_ACTOR, overwrite=False)
        except Exception as e:  # noqa: BLE001 - report per item, keep applying the rest
            return ApplyResult(status="failed", message=str(e) or type(e).__name__)
        return ApplyResult(status="ok", message=_summary(plan))


def _summary(plan: RowPlan) -> str:
    n_c, n_t = len(plan.contact_changes), len(plan.tag_changes)
    if not plan.changed:
        return f"{plan.fqn}: no changes"
    return f"{plan.fqn}: {n_c} contact field(s), {n_t} tag(s)"
