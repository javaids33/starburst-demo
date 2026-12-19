from pathlib import Path
from typing import Any

from console_api.core.feature import Feature

from .bundle import NotifyBundleProvider
from .router import router
from .service import NotifyService
from .worker import run

TEAM_CREATED = ("create", "created")
TEAM_DELETED = ("delete", "deleted")


async def startup(ctx: Any) -> None:
    svc = NotifyService(ctx)
    ctx.registry.register("service", "notify", svc)
    ctx.registry.register("bundle_provider", "notify", NotifyBundleProvider())

    @ctx.bus.on("team.changed")
    async def _on_team(evt: dict[str, Any]) -> None:
        team, action = evt.get("team"), evt.get("action")
        if not team:
            return
        if action in TEAM_CREATED or action == "update":
            await svc.ensure_team_channel(team)
        elif action in TEAM_DELETED:
            await svc.remove_team_channel(team)

    @ctx.bus.on("incident.opened")
    async def _on_incident_opened(evt: dict[str, Any]) -> None:
        detail = evt.get("detail") or {}
        body = detail.get("message") or detail.get("error") or evt.get("title") or ""
        await svc.send(
            kind=evt.get("kind") or "incident",
            title=evt.get("title") or "Incident opened",
            body=str(body),
            severity=evt.get("severity") or "warning",
            fqn=evt.get("fqn"),
            link=f"/observability/incidents?id={evt['id']}" if evt.get("id") is not None else None,
            dedup_key=f"incident:{evt.get('id')}",
        )

    @ctx.bus.on("incident.resolved")
    async def _on_incident_resolved(evt: dict[str, Any]) -> None:
        await svc.send(
            kind=evt.get("kind") or "incident",
            title=f"Resolved: {evt.get('title') or 'incident'}",
            body=str(evt.get("resolution") or "The incident was resolved."),
            severity="info",  # recoveries are informational whatever the original severity
            fqn=evt.get("fqn"),
            link=f"/observability/incidents?id={evt['id']}" if evt.get("id") is not None else None,
            dedup_key=f"incident:{evt.get('id')}:resolved",
        )


FEATURE = Feature(
    id="notify",
    title="Notifications",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
    optional=["teams", "gov_tags", "incidents"],
)
