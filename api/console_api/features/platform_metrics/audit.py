# ruff: noqa: E501
"""Grant / team-member / team-mapping audit trail by snapshot diff (read-only on the owning tables).

workflow_rbac and teams keep no history, so the worker snapshots their tables every tick and records what changed.
The first snapshot of each kind is a silent baseline. A change is timestamped when it is noticed (within one tick)."""

from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb

from . import testdata

SOURCES = {
    "grant": "SELECT team, catalog, schema_name, allow_write FROM workflow_rbac_grants",
    "member": "SELECT t.name AS team, m.user_name, m.role FROM teams_members m JOIN teams_teams t ON t.id = m.team_id",
    "mapping": "SELECT x.id, t.name AS team, x.match_type, x.pattern, x.priority FROM teams_mappings x JOIN teams_teams t ON t.id = x.team_id",
}


def entry(kind: str, row: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    """(key, doc, subject) of one source row."""
    if kind == "grant":
        key = f"{row['team']}|{row['catalog']}|{row['schema_name']}"
        return key, {"team": row["team"], "catalog": row["catalog"], "schema": row["schema_name"],
                     "allow_write": bool(row["allow_write"])}, f"{row['team']} -> {row['catalog']}.{row['schema_name']}"
    if kind == "member":
        return (f"{row['team']}|{row['user_name']}", {"team": row["team"], "role": row["role"]}, row["user_name"])
    return (str(row["id"]), {"team": row["team"], "match_type": row["match_type"], "pattern": row["pattern"],
                             "priority": int(row["priority"])}, f"{row['match_type']}:{row['pattern']}")


def diff(kind: str, old: dict[str, dict[str, Any]], new: dict[str, tuple[dict[str, Any], str]]) -> list[tuple[str, str, dict[str, Any]]]:
    """[(action, subject, detail)] between the stored snapshot docs and the current rows."""
    out: list[tuple[str, str, dict[str, Any]]] = []
    for k, (doc, subject) in new.items():
        if k not in old:
            out.append(("add", subject, doc))
        elif old[k] != doc:
            out.append(("change", subject, {**doc, "was": old[k]}))
    for k, doc in old.items():
        if k not in new:
            out.append(("remove", _subject_of(kind, k, doc), doc))
    return out


def is_test_change(subject: str, detail: dict[str, Any]) -> bool:
    """A change made by or for test data (test team, test user, test schema)."""
    return (testdata.is_test_team(detail.get("team")) or testdata.is_test_user(subject) or testdata.is_test_fqn(detail.get("schema"))
            or testdata.is_test_fqn(subject.split(" -> ")[-1]))


def _subject_of(kind: str, key: str, doc: dict[str, Any]) -> str:
    if kind == "grant":
        t, c, s = key.split("|", 2)
        return f"{t} -> {c}.{s}"
    if kind == "member":
        return key.split("|", 1)[1]
    return f"{doc.get('match_type')}:{doc.get('pattern')}"


async def snapshot_once(db: Any) -> dict[str, int]:
    """Diff each source against its snapshot, record events, store the new snapshot. Returns events per kind."""
    counts: dict[str, int] = {}
    for kind, sql in SOURCES.items():
        try:
            rows = await db.fetch(sql)
        except Exception:  # owning feature not installed
            continue
        new = {}
        for r in rows:
            key, doc, subject = entry(kind, r)
            new[key] = (doc, subject)
        stored = await db.fetch("SELECT key, doc FROM platform_metrics_snapshot WHERE kind = %s", kind)
        baseline = await db.fetchval("SELECT value FROM platform_metrics_state WHERE key = %s", f"audit_baseline_{kind}")
        events = [] if not baseline else [e for e in diff(kind, {r["key"]: r["doc"] for r in stored}, new) if not is_test_change(e[1], e[2])]
        async with db.transaction() as tx:
            for action, subject, detail in events:
                await tx.execute("INSERT INTO platform_metrics_audit (kind, action, subject, detail) VALUES (%s, %s, %s, %s)",
                                 kind, action, subject, Jsonb(detail))
            if events or not baseline:
                await tx.execute("DELETE FROM platform_metrics_snapshot WHERE kind = %s", kind)
                await tx.executemany("INSERT INTO platform_metrics_snapshot (kind, key, doc) VALUES (%s, %s, %s)",
                                     [(kind, k, Jsonb(doc)) for k, (doc, _) in new.items()])
            if not baseline:
                await tx.execute("INSERT INTO platform_metrics_state (key, value) VALUES (%s, '1') ON CONFLICT (key) DO NOTHING",
                                 f"audit_baseline_{kind}")
        counts[kind] = len(events)
    return counts
