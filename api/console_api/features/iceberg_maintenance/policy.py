"""Iceberg maintenance policies: pure rules (table, statements, session, cron) and the job/schedule orchestration.

A policy on `catalog.schema.table` owns three generated jobs (one per action) and up to three schedules:
    optimize -> ALTER TABLE t EXECUTE optimize
    expire   -> ALTER TABLE t EXECUTE expire_snapshots(retention_threshold => 'Nd')
    orphans  -> ALTER TABLE t EXECUTE remove_orphan_files(retention_threshold => 'Nd')
Jobs live in the `jobs` feature and schedules in the `schedules` feature; this module only uses their registry services.
"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime
from typing import Any

from croniter import croniter

from ...core.sqlsafe import fqn, qualified, split_fqn, validate_ident

ACTIONS = ("optimize", "expire", "orphans")
CRON_FIELD = {"optimize": "optimize_cron", "expire": "expire_cron", "orphans": "orphan_cron"}
# Trino refuses retention thresholds below these unless the session property is lowered (docs/trino-verified.md).
SESSION_KEY = {
    "expire": "iceberg.expire_snapshots_min_retention",
    "orphans": "iceberg.remove_orphan_files_min_retention",
}
DEFAULT_RETENTION_DAYS = 7
JOB_TIMEOUT_S = 6 * 3600
GENERATED_BY = "iceberg_maintenance"
JOB_PREFIX = "iceberg_maintenance"


class PolicyError(ValueError):
    """Invalid policy input (HTTP 422)."""


class PolicyConflict(Exception):
    """Name clash with an object this feature does not own (HTTP 409)."""


class ServiceUnavailable(Exception):
    """A required registry service (jobs / schedules) is not installed (HTTP 503)."""


def parse_table(table_fqn: str) -> tuple[str, str, str]:
    """Return (catalog, schema, table) in canonical (lowercase) form, or raise PolicyError."""
    try:
        parts = split_fqn(str(table_fqn or ""))
    except ValueError as e:
        raise PolicyError(f"invalid table name: {e}") from e
    if len(parts) != 3:
        raise PolicyError("table_fqn must be catalog.schema.table")
    for p in parts:
        if "$" in p:
            raise PolicyError("table_fqn must not include a $ metadata suffix")
        try:
            validate_ident(p)
        except ValueError as e:
            raise PolicyError(str(e)) from e
    return parts[0], parts[1], parts[2]


def canonical_table(table_fqn: str) -> str:
    cat, sch, tbl = parse_table(table_fqn)
    return fqn(cat, sch, tbl)


def validate_cron(expr: str | None) -> str | None:
    """None/blank means 'no schedule'. Otherwise a 5-field cron that fires at most once a minute."""
    if expr is None or not str(expr).strip():
        return None
    expr = str(expr).strip()
    if not croniter.is_valid(expr):
        raise PolicyError(f"invalid cron expression: {expr!r}")
    it = croniter(expr, datetime(2020, 1, 1, tzinfo=UTC))
    first = it.get_next(datetime)
    second = it.get_next(datetime)
    if (second - first).total_seconds() < 60:
        raise PolicyError("cron interval must be at least 1 minute")
    return expr


def check_retention(retention_days: int, *, is_admin: bool) -> int:
    if not isinstance(retention_days, int) or isinstance(retention_days, bool) or retention_days < 1:
        raise PolicyError("retention_days must be a positive integer")
    if retention_days < DEFAULT_RETENTION_DAYS and not is_admin:
        raise PolicyError(
            f"retention_days below {DEFAULT_RETENTION_DAYS} requires an admin (Trino minimum retention)"
        )
    return retention_days


def job_name(table: str, action: str) -> str:
    return f"{JOB_PREFIX}.{table}.{action}"


def schedule_name(table: str, action: str) -> str:
    return f"{JOB_PREFIX}:{table}:{action}"


def statements_for(action: str, table: str, retention_days: int) -> list[dict[str, Any]]:
    cat, sch, tbl = split_fqn(table)
    target = qualified(cat, sch, tbl)
    if action == "optimize":
        sql = f"ALTER TABLE {target} EXECUTE optimize"
    elif action == "expire":
        sql = f"ALTER TABLE {target} EXECUTE expire_snapshots(retention_threshold => '{retention_days}d')"
    elif action == "orphans":
        sql = f"ALTER TABLE {target} EXECUTE remove_orphan_files(retention_threshold => '{retention_days}d')"
    else:
        raise PolicyError(f"unknown action {action!r}")
    return [{"kind": "sql", "sql": sql}]


def session_for(action: str, retention_days: int) -> dict[str, str]:
    """Session properties the job version carries: only short retentions (admin-only) need the override."""
    key = SESSION_KEY.get(action)
    if key is None or retention_days >= DEFAULT_RETENTION_DAYS:
        return {}
    return {key: f"{retention_days}d"}


def job_spec(table: str, action: str, retention_days: int, owner: str | None) -> dict[str, Any]:
    cat, sch, _ = split_fqn(table)
    return {
        "name": job_name(table, action),
        "statements": statements_for(action, table, retention_days),
        "session": session_for(action, retention_days),
        "catalog": cat,
        "schema_name": sch,
        "owner": owner,
        "description": f"Iceberg {action} for {table} (generated by iceberg_maintenance)",
        "generated": True,
        "generated_by": GENERATED_BY,
        "timeout_s": JOB_TIMEOUT_S,
        "labels": {"feature": "iceberg_maintenance", "table": table, "action": action},
    }


async def _maybe_await(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


def _services(ctx: Any) -> tuple[Any, Any]:
    jobs = ctx.registry.service("jobs")
    schedules = ctx.registry.service("schedules")
    if jobs is None or schedules is None:
        raise ServiceUnavailable("iceberg_maintenance needs the jobs and schedules features")
    return jobs, schedules


async def _ensure_job(jobs: Any, spec: dict[str, Any], owner: str | None) -> str:
    """Create the generated job, or re-use an earlier generated job of the same name (e.g. after a policy delete)."""
    existing = await _maybe_await(jobs.get_job(spec["name"]))
    if existing is None:
        return str(await _maybe_await(jobs.create_job({**spec, "created_by": owner})))
    if existing.get("generated_by") != GENERATED_BY:
        raise PolicyConflict(f"a job named {spec['name']!r} already exists and is not generated by iceberg_maintenance")
    update = {k: spec[k] for k in (
        "statements", "session", "catalog", "schema_name", "owner", "description", "timeout_s", "labels",
    )}
    update["enabled"] = True
    await _maybe_await(jobs.update_job(existing["id"], update))
    return str(existing["id"])


async def apply(ctx: Any, policy: dict[str, Any], owner: str | None) -> tuple[dict[str, str], dict[str, str]]:
    """Make the generated jobs and schedules match the policy. Returns (job_ids, schedule_ids) keyed by action."""
    jobs, schedules = _services(ctx)
    table = policy["table_fqn"]
    job_ids: dict[str, str] = {}
    schedule_ids: dict[str, str] = {}
    for action in ACTIONS:
        jid = await _ensure_job(jobs, job_spec(table, action, int(policy["retention_days"]), owner), owner)
        job_ids[action] = jid
        cron = policy.get(CRON_FIELD[action])
        if not cron:
            # cron removed (or never set): stop any schedule left over from an earlier version of the policy
            await _pause(schedules, jid, table, action)
            continue
        row = await _maybe_await(schedules.upsert_for_target(
            "job", jid, cron,
            name=schedule_name(table, action), target_name=job_name(table, action),
            enabled=bool(policy["enabled"]), owner=owner,
        ))
        schedule_ids[action] = str(row["id"])
        if not policy["enabled"]:
            await _pause(schedules, jid, table, action)
    return job_ids, schedule_ids


async def _pause(schedules: Any, job_id: str, table: str, action: str) -> None:
    await _maybe_await(schedules.pause_for_target("job", job_id, schedule_name(table, action)))


async def pause_all(ctx: Any, policy: dict[str, Any]) -> None:
    """Disable path: pause every schedule of the policy (no-op when the schedules service is absent)."""
    schedules = ctx.registry.service("schedules")
    if schedules is None:
        return
    for action in ACTIONS:
        jid = (policy.get("job_ids") or {}).get(action)
        if jid:
            await _pause(schedules, jid, policy["table_fqn"], action)


async def disable_jobs(ctx: Any, policy: dict[str, Any]) -> None:
    """Delete path: generated jobs cannot be deleted through the jobs API, so they are disabled (kept for history)."""
    jobs = ctx.registry.service("jobs")
    if jobs is None:
        return
    for jid in (policy.get("job_ids") or {}).values():
        await _maybe_await(jobs.update_job(jid, {"enabled": False}))
