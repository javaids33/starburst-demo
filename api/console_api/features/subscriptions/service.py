"""Subscription matching and delivery. `kinds` empty = all kinds."""
from __future__ import annotations

from typing import Any

SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
DEPTH = 10


def _lineage(ctx: Any) -> Any:
    return ctx.registry.get("service", "lineage")


def _notify(ctx: Any) -> Any:
    return ctx.registry.get("service", "notify")


def _sev_ok(sub_min: str | None, severity: str | None) -> bool:
    return SEVERITY_RANK.get(severity or "warning", 1) >= SEVERITY_RANK.get(sub_min or "info", 0)


def _kind_ok(kinds: list[str] | None, kind: str | None) -> bool:
    return not kinds or kind in kinds


async def reachable(ctx: Any, fqn: str) -> dict[str, list[str]]:
    """{subject_fqn: path from fqn to subject}; includes fqn itself with path [fqn]."""
    out: dict[str, list[str]] = {fqn: [fqn]}
    svc = _lineage(ctx)
    if svc is None:
        return out
    try:
        rows = await svc.downstream(fqn, depth=DEPTH)
    except Exception:  # lineage unavailable: degrade to direct subscribers only
        ctx.log.warning("subscriptions: lineage.downstream failed for %s", fqn, exc_info=True)
        return out
    for r in rows:
        f = str(r["fqn"]).lower()
        path = [str(p).lower() for p in (r.get("path") or [])]
        if not path or path[0] != fqn:
            path = [fqn, *path]
        if path[-1] != f:
            path.append(f)
        out.setdefault(f, path)
    return out


async def match(ctx: Any, fqn: str, kind: str | None, severity: str | None) -> list[dict[str, Any]]:
    """Matching subscriptions, each with `path` (list of fqns from the failing object to the subject)."""
    fqn = fqn.lower()
    paths = await reachable(ctx, fqn)
    subs = await ctx.db.fetch(
        "SELECT * FROM subscriptions_subs WHERE subject_fqn = ANY(%s) ORDER BY id", list(paths)
    )
    out = []
    for s in subs:
        direct = s["subject_fqn"] == fqn
        if not direct and not s.get("include_upstream", True):
            continue
        if not _kind_ok(s.get("kinds"), kind) or not _sev_ok(s.get("min_severity"), severity):
            continue
        out.append({**s, "path": paths[s["subject_fqn"]]})
    return out


def _detail_error(evt: dict[str, Any]) -> str:
    d = evt.get("detail") or {}
    if isinstance(d, dict):
        return str(d.get("error") or d.get("message") or "")
    return ""


async def on_incident_opened(ctx: Any, evt: dict[str, Any]) -> list[int]:
    """Notify every matching subscriber once per incident. Returns the sub ids notified."""
    fqn, inc_id = evt.get("fqn"), evt.get("id")
    notify = _notify(ctx)
    if not fqn or inc_id is None or notify is None:
        return []
    kind = evt.get("kind") or "incident"
    done: list[int] = []
    for s in await match(ctx, fqn, kind, evt.get("severity")):
        claimed = await ctx.db.fetchrow(
            "INSERT INTO subscriptions_deliveries (sub_id, incident_id) VALUES (%s, %s) "
            "ON CONFLICT DO NOTHING RETURNING sub_id",
            s["id"], inc_id,
        )
        if claimed is None:
            continue
        body = " -> ".join(s["path"])
        err = _detail_error(evt)
        if err:
            body += f"\n{err}"
        try:
            await notify.send(
                kind=kind, title=f"Upstream {evt.get('fqn')} {kind}", body=body,
                severity=evt.get("severity") or "warning", fqn=s["subject_fqn"],
                link=f"/observability/incidents?id={inc_id}", recipients=[s["subscriber"]],
                dedup_key=f"sub:{s['id']}:{inc_id}",
            )
            done.append(s["id"])
        except Exception:
            ctx.log.warning("subscriptions: notify failed for sub %s", s["id"], exc_info=True)
            await ctx.db.execute(
                "DELETE FROM subscriptions_deliveries WHERE sub_id = %s AND incident_id = %s", s["id"], inc_id
            )
    return done


async def on_incident_resolved(ctx: Any, evt: dict[str, Any]) -> list[int]:
    """Resolved note to the subscribers that were told about this incident (and still exist)."""
    inc_id = evt.get("id")
    notify = _notify(ctx)
    if inc_id is None or notify is None:
        return []
    rows = await ctx.db.fetch(
        "SELECT s.* FROM subscriptions_deliveries d JOIN subscriptions_subs s ON s.id = d.sub_id "
        "WHERE d.incident_id = %s ORDER BY s.id",
        inc_id,
    )
    kind = evt.get("kind") or "incident"
    done: list[int] = []
    for s in rows:
        try:
            await notify.send(
                kind=kind, title=f"Resolved: upstream {evt.get('fqn')} {kind}",
                body=str(evt.get("resolution") or "The incident was resolved."), severity="info",
                fqn=s["subject_fqn"], link=f"/observability/incidents?id={inc_id}",
                recipients=[s["subscriber"]], dedup_key=f"sub:{s['id']}:{inc_id}:resolved",
            )
            done.append(s["id"])
        except Exception:
            ctx.log.warning("subscriptions: resolved notify failed for sub %s", s["id"], exc_info=True)
    return done


async def _upstream_fqns(ctx: Any, fqn: str) -> dict[str, list[str]]:
    """{upstream_fqn: path from upstream to fqn}; empty when lineage is unavailable."""
    svc = _lineage(ctx)
    if svc is None:
        return {}
    try:
        rows = await svc.upstream(fqn, depth=DEPTH)
    except Exception:
        ctx.log.warning("subscriptions: lineage.upstream failed for %s", fqn, exc_info=True)
        return {}
    out: dict[str, list[str]] = {}
    for r in rows:
        f = str(r["fqn"]).lower()
        if f != fqn:
            out.setdefault(f, [str(p).lower() for p in (r.get("path") or [])])
    return out


async def enrich(ctx: Any, subs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add `state` (ok | failed | upstream_failed), the open `incident`, and `last_notified_at`/`last_incident_id`."""
    if not subs:
        return []
    ups = {s["subject_fqn"]: await _upstream_fqns(ctx, s["subject_fqn"]) if s.get("include_upstream", True) else {}
           for s in subs}
    fqns = sorted({f for s in subs for f in (s["subject_fqn"], *ups[s["subject_fqn"]])})
    incidents = await ctx.db.fetch(
        "SELECT id, fqn, kind, severity, title, opened_at FROM incidents_incidents "
        "WHERE status <> 'resolved' AND lower(fqn) = ANY(%s) ORDER BY severity = 'critical' DESC, opened_at DESC",
        fqns,
    )
    by_fqn: dict[str, dict[str, Any]] = {}
    for i in incidents:
        by_fqn.setdefault(str(i["fqn"]).lower(), i)
    last = await ctx.db.fetch(
        "SELECT DISTINCT ON (sub_id) sub_id, incident_id, sent_at FROM subscriptions_deliveries "
        "WHERE sub_id = ANY(%s) ORDER BY sub_id, sent_at DESC",
        [s["id"] for s in subs],
    )
    last_by = {r["sub_id"]: r for r in last}
    out = []
    for s in subs:
        subj = s["subject_fqn"]
        state, inc, cause = "ok", None, None
        if subj in by_fqn:
            state, inc, cause = "failed", by_fqn[subj], [subj]
        else:
            for f in ups[subj]:
                if f in by_fqn:
                    state, inc, cause = "upstream_failed", by_fqn[f], [f, subj]
                    break
        d = last_by.get(s["id"])
        out.append({
            **s, "state": state, "incident": inc, "cause_path": cause,
            "last_notified_at": d["sent_at"] if d else None, "last_incident_id": d["incident_id"] if d else None,
        })
    return out
