"""Team attribution: resolve and persist chargeback_query_team rows."""

from __future__ import annotations

from typing import Any

UNASSIGNED = "Unassigned"

UPSERT = (
    "INSERT INTO chargeback_query_team (query_id, team, resolved_by, resolved_at) VALUES (%s, %s, %s, now()) "
    "ON CONFLICT (query_id) DO UPDATE SET team = EXCLUDED.team, resolved_by = EXCLUDED.resolved_by, "
    "resolved_at = now()"
)


def resolved_by(ev: dict[str, Any]) -> str:
    """How the team was derived (informational): the strongest signal present on the event."""
    for t in ev.get("client_tags") or []:
        if str(t).startswith("team:"):
            return "client_tag"
    return "rules"


async def resolve_events(ctx: Any, events: list[dict[str, Any]]) -> int:
    svc = ctx.registry.service("teams")
    rows: list[tuple[Any, ...]] = []
    for ev in events:
        if svc is None:
            team = UNASSIGNED
        else:
            team = await svc.resolve_team(
                ev.get("user_name") or "unknown",
                list(ev.get("groups") or []),
                list(ev.get("client_tags") or []),
                ev.get("source"),
                (ev.get("catalogs") or [ev.get("catalog")])[0] if (ev.get("catalogs") or ev.get("catalog")) else None,
                ev.get("client_info"),
            )
        rows.append((ev["query_id"], team or UNASSIGNED, resolved_by(ev)))
    if rows:
        await ctx.db.executemany(UPSERT, rows)
    return len(rows)
