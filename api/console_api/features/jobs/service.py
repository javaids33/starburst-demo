"""Job registry operations shared by the router, the registry service and the bundle provider."""

from __future__ import annotations

import re
import uuid
from typing import Any

from ...core.db import Jsonb
from . import params as P

MAX_STATEMENTS = 100
TRIGGERS = ("manual", "cron", "dag", "data", "api")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}$")

JOB_FIELDS = (
    "owner", "team", "description", "enabled", "retries", "retry_backoff_s", "timeout_s", "catalog",
    "schema_name", "template_id", "labels", "generated", "generated_by",
)


class JobError(ValueError):
    """Invalid job spec (HTTP 422)."""


class Conflict(Exception):
    """Duplicate name / generated job (HTTP 409)."""


class NotFound(KeyError):
    pass


def _uid(v: Any) -> uuid.UUID:
    return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))


def validate_statements(statements: Any) -> list[dict[str, Any]]:
    if not isinstance(statements, list) or not statements:
        raise JobError("a job needs at least one statement")
    if len(statements) > MAX_STATEMENTS:
        raise JobError(f"a job may have at most {MAX_STATEMENTS} statements")
    out: list[dict[str, Any]] = []
    for i, st in enumerate(statements, 1):
        if not isinstance(st, dict):
            raise JobError(f"statement {i} must be an object")
        kind = st.get("kind", "sql")
        if kind == "sql":
            sql = st.get("sql")
            if not isinstance(sql, str) or not sql.strip():
                raise JobError(f"statement {i}: sql is empty")
            out.append({"kind": "sql", "sql": sql})
        elif kind == "action":
            if not st.get("action"):
                raise JobError(f"statement {i}: action name is required")
            out.append({"kind": "action", "action": str(st["action"]), "args": st.get("args") or {}})
        else:
            raise JobError(f"statement {i}: unknown kind {kind!r}")
    return out


def normalize_spec(spec: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    spec = dict(spec)
    if "schema" in spec and "schema_name" not in spec:
        spec["schema_name"] = spec.pop("schema")
    if "name" in spec or not partial:
        if not NAME_RE.match(str(spec.get("name") or "")):
            raise JobError("name must be 1-128 chars of letters, digits, '_', '-', '.'")
    for k in ("retries", "retry_backoff_s", "timeout_s"):
        if k in spec and spec[k] is not None:
            try:
                spec[k] = int(spec[k])
            except (TypeError, ValueError) as e:
                raise JobError(f"{k} must be an integer") from e
            if spec[k] < 0 or (k == "timeout_s" and spec[k] == 0):
                raise JobError(f"{k} out of range")
    if "statements" in spec:
        spec["statements"] = validate_statements(spec["statements"])
    elif not partial:
        raise JobError("a job needs at least one statement")
    if "params" in spec and not isinstance(spec["params"], dict):
        raise JobError("params must be an object")
    if "session" in spec and not isinstance(spec["session"], dict):
        raise JobError("session must be an object")
    if "labels" in spec and not isinstance(spec["labels"], dict):
        raise JobError("labels must be an object")
    return spec


def _validate_params(statements: list[dict[str, Any]], params: dict[str, Any]) -> None:
    try:
        P.validate_declarations(statements, params)
    except P.ParamError as e:
        raise JobError(str(e)) from e


async def get_job(db: Any, job_id: Any) -> dict[str, Any] | None:
    """Job row by uuid or by name."""
    try:
        row = await db.fetchrow("SELECT * FROM jobs_jobs WHERE id = %s", _uid(job_id))
    except ValueError:
        row = await db.fetchrow("SELECT * FROM jobs_jobs WHERE name = %s", str(job_id))
    return row


async def get_version(db: Any, job_id: Any, version: int) -> dict[str, Any] | None:
    return await db.fetchrow("SELECT * FROM jobs_versions WHERE job_id = %s AND version = %s", _uid(job_id), version)


async def create_job(ctx: Any, spec: dict[str, Any], created_by: str | None = None) -> str:
    spec = normalize_spec(spec)
    statements, params = spec["statements"], spec.get("params") or {}
    _validate_params(statements, params)
    jid = uuid.uuid4()
    cols = [k for k in JOB_FIELDS if k in spec]
    vals = [Jsonb(spec[k]) if k == "labels" else spec[k] for k in cols]
    async with ctx.db.transaction() as tx:
        if await tx.fetchval("SELECT 1 FROM jobs_jobs WHERE name = %s", spec["name"]):
            raise Conflict(f"job {spec['name']!r} already exists")
        await tx.execute(
            f"INSERT INTO jobs_jobs (id, name, current_version{''.join(', ' + c for c in cols)}) "
            f"VALUES (%s, %s, 1{', %s' * len(cols)})",
            jid, spec["name"], *vals,
        )
        await tx.execute(
            "INSERT INTO jobs_versions (job_id, version, statements, params, session, created_by) "
            "VALUES (%s, 1, %s, %s, %s, %s)",
            jid, Jsonb(statements), Jsonb(params), Jsonb(spec.get("session") or {}),
            created_by or spec.get("created_by") or spec.get("owner"),
        )
    return str(jid)


async def update_job(
    ctx: Any, job_id: Any, spec: dict[str, Any], created_by: str | None = None, allow_generated: bool = False
) -> dict[str, Any]:
    """Update job fields; statements/params/session create a new version. Returns {id, version, created_version}."""
    spec = normalize_spec(spec, partial=True)
    async with ctx.db.transaction() as tx:
        job = await get_job(tx, job_id)
        if job is None:
            raise NotFound(str(job_id))
        if job["generated"] and not allow_generated:
            raise Conflict("generated jobs are managed by their owner and cannot be edited")
        jid = job["id"]
        if "name" in spec and spec["name"] != job["name"]:
            if await tx.fetchval("SELECT 1 FROM jobs_jobs WHERE name = %s", spec["name"]):
                raise Conflict(f"job {spec['name']!r} already exists")
            await tx.execute("UPDATE jobs_jobs SET name = %s WHERE id = %s", spec["name"], jid)
        cols = [k for k in JOB_FIELDS if k in spec]
        if cols:
            await tx.execute(
                f"UPDATE jobs_jobs SET {', '.join(c + ' = %s' for c in cols)} WHERE id = %s",
                *[Jsonb(spec[c]) if c == "labels" else spec[c] for c in cols], jid,
            )
        version = job["current_version"]
        created = False
        if any(k in spec for k in ("statements", "params", "session")):
            await tx.fetchval("SELECT 1 FROM jobs_jobs WHERE id = %s FOR UPDATE", jid)
            cur = await get_version(tx, jid, version) or {}
            statements = spec.get("statements", cur.get("statements") or [])
            params = spec.get("params", cur.get("params") or {})
            session = spec.get("session", cur.get("session") or {})
            _validate_params(statements, params)
            version = int(await tx.fetchval(
                "SELECT COALESCE(max(version), 0) + 1 FROM jobs_versions WHERE job_id = %s", jid))
            await tx.execute(
                "INSERT INTO jobs_versions (job_id, version, statements, params, session, created_by) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                jid, version, Jsonb(statements), Jsonb(params), Jsonb(session), created_by,
            )
            await tx.execute("UPDATE jobs_jobs SET current_version = %s WHERE id = %s", version, jid)
            created = True
    return {"id": str(jid), "version": version, "created_version": created}


async def rollback(ctx: Any, job_id: Any, version: int, created_by: str | None = None) -> dict[str, Any]:
    """Create a new version that copies `version`."""
    job = await get_job(ctx.db, job_id)
    if job is None:
        raise NotFound(str(job_id))
    old = await get_version(ctx.db, job["id"], version)
    if old is None:
        raise NotFound(f"version {version}")
    return await update_job(
        ctx, job["id"], {"statements": old["statements"], "params": old["params"], "session": old["session"]},
        created_by=created_by,
    )


async def delete_job(ctx: Any, job_id: Any) -> bool:
    job = await get_job(ctx.db, job_id)
    if job is None:
        return False
    if job["generated"]:
        raise Conflict("generated jobs are managed by their owner and cannot be deleted")
    await ctx.db.execute("DELETE FROM jobs_jobs WHERE id = %s", job["id"])
    return True


async def enqueue_run(
    ctx: Any,
    job_id: Any,
    trigger: str = "manual",
    params: dict[str, Any] | None = None,
    run_as: str | None = None,
    extra_tags: Any = (),
) -> str:
    """Queue a run of the job's current version. Returns the run id."""
    job = await get_job(ctx.db, job_id)
    if job is None:
        raise NotFound(str(job_id))
    if trigger not in TRIGGERS:
        raise JobError(f"unknown trigger {trigger!r}")
    ver = await get_version(ctx.db, job["id"], job["current_version"])
    if ver is None:
        raise NotFound(f"version {job['current_version']}")
    try:
        resolved = P.resolve(ver["params"] or {}, params)
    except P.ParamError as e:
        raise JobError(str(e)) from e
    rid = uuid.uuid4()
    await ctx.db.execute(
        "INSERT INTO jobs_runs (id, job_id, version, trigger, state, params, run_as, extra_tags) "
        "VALUES (%s, %s, %s, %s, 'queued', %s, %s, %s)",
        rid, job["id"], job["current_version"], trigger, Jsonb(resolved),
        run_as or job.get("owner") or ctx.settings.trino_user, list(extra_tags or ()),
    )
    return str(rid)


async def get_run(ctx: Any, run_id: Any, *, statements: bool = True) -> dict[str, Any] | None:
    try:
        rid = _uid(run_id)
    except ValueError:
        return None
    run = await ctx.db.fetchrow(
        "SELECT r.*, j.name AS job_name, j.team FROM jobs_runs r JOIN jobs_jobs j ON j.id = r.job_id WHERE r.id = %s",
        rid,
    )
    if run is None:
        return None
    if statements:
        run["statements"] = await ctx.db.fetch(
            "SELECT * FROM jobs_run_statements WHERE run_id = %s ORDER BY idx", rid
        )
    return run
