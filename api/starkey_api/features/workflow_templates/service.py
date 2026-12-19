"""Template CRUD, preview and instantiation (creates a jobs_api job through the registry service 'jobs')."""

from __future__ import annotations

import inspect
import re
from typing import Any

from ...core.db import Jsonb
from ...core.sqlsafe import quote_ident, split_fqn, sql_literal
from ...core.tags import source_for
from . import templates as T

TEMPLATE_TABLE = "workflow_templates_templates"
SOURCE = source_for("workflow_templates")


class NotFound(KeyError):
    pass


class Conflict(Exception):
    pass


def _view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row.get("description"),
        "kind": row.get("kind", "job"),
        "parameters": row.get("parameters") or [],
        "statements": row.get("body") or [],
        "version": row.get("version", 1),
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


async def list_templates(db: Any, q: str | None = None) -> list[dict[str, Any]]:
    rows = await db.fetch(
        f"SELECT * FROM {TEMPLATE_TABLE} WHERE (%s::text IS NULL OR name ILIKE '%%' || %s || '%%' "
        "OR id ILIKE '%%' || %s || '%%') ORDER BY name",
        q,
        q,
        q,
    )
    return [_view(r) for r in rows]


async def get_template(db: Any, tid: str) -> dict[str, Any] | None:
    row = await db.fetchrow(f"SELECT * FROM {TEMPLATE_TABLE} WHERE id = %s", tid)
    return _view(row) if row else None


async def create_template(db: Any, body: dict[str, Any], user: str | None) -> dict[str, Any]:
    tid = body.get("id")
    if not isinstance(tid, str) or not T.TEMPLATE_ID_RE.match(tid):
        raise T.TemplateError("id must be 1-63 chars of lowercase letters, digits and '_', starting with a letter")
    name = body.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise T.TemplateError("name is required (max 200 characters)")
    if body.get("kind", "job") != "job":
        raise T.TemplateError("kind must be 'job'")
    params, stmts = T.validate_definition(body.get("parameters", []), body.get("statements"))
    async with db.transaction() as tx:
        if await tx.fetchval(f"SELECT 1 FROM {TEMPLATE_TABLE} WHERE id = %s", tid):
            raise Conflict(f"template {tid!r} already exists")
        await tx.execute(
            f"INSERT INTO {TEMPLATE_TABLE} (id, name, description, kind, parameters, body, version, created_by) "
            "VALUES (%s, %s, %s, 'job', %s, %s, 1, %s)",
            tid,
            name.strip(),
            body.get("description"),
            Jsonb(params),
            Jsonb(stmts),
            user,
        )
    return await get_template(db, tid)  # type: ignore[return-value]


async def update_template(db: Any, tid: str, patch: dict[str, Any]) -> dict[str, Any]:
    if "kind" in patch and patch["kind"] != "job":
        raise T.TemplateError("kind must be 'job'")
    async with db.transaction() as tx:
        cur = await tx.fetchrow(f"SELECT * FROM {TEMPLATE_TABLE} WHERE id = %s FOR UPDATE", tid)
        if cur is None:
            raise NotFound(tid)
        name = patch.get("name", cur["name"])
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise T.TemplateError("name is required (max 200 characters)")
        params, stmts = T.validate_definition(
            patch.get("parameters", cur["parameters"]), patch.get("statements", cur["body"])
        )
        await tx.execute(
            f"UPDATE {TEMPLATE_TABLE} SET name = %s, description = %s, parameters = %s, body = %s, "
            "version = version + 1, updated_at = now() WHERE id = %s",
            name.strip(),
            patch.get("description", cur["description"]),
            Jsonb(params),
            Jsonb(stmts),
            tid,
        )
    return await get_template(db, tid)  # type: ignore[return-value]


async def delete_template(db: Any, tid: str) -> bool:
    return bool(await db.execute(f"DELETE FROM {TEMPLATE_TABLE} WHERE id = %s", tid))


async def table_exists(ctx: Any, fqn: str, user: str | None) -> bool:
    catalog, schema, table = split_fqn(fqn)
    sql = (
        f"SELECT table_name FROM {quote_ident(catalog)}.information_schema.tables "
        f"WHERE table_schema = {sql_literal(schema)} AND table_name = {sql_literal(table)}"
    )
    res = await ctx.trino.execute_checked(sql, user=user, source=SOURCE)
    return bool(res.rows)


async def resolve(ctx: Any, tpl: dict[str, Any], supplied: Any, user: str | None) -> dict[str, Any]:
    """Resolve parameter values and check that every table parameter exists. Raises TemplateError (422)."""
    values = T.resolve_values(tpl["parameters"], supplied)
    for p in tpl["parameters"]:
        if p["type"] == "table" and not await table_exists(ctx, values[p["name"]], user):
            raise T.TemplateError(f"parameter {p['name']!r}: table {values[p['name']]} does not exist")
    return values


def preview(tpl: dict[str, Any], values: dict[str, Any]) -> list[str]:
    return T.render(tpl["statements"], tpl["parameters"], values)


async def _call(fn: Any, *args: Any, **kw: Any) -> Any:
    res = fn(*args, **kw)
    if inspect.isawaitable(res):
        res = await res
    return res


async def check_writes_policy(ctx: Any, user: str | None, team: str | None, statements: list[dict[str, Any]]) -> None:
    """Same policy hooks as the jobs API: optional 'workflow_rbac' authz and check_writes."""
    authz = ctx.registry.get("authz", "workflow_rbac")
    if authz is not None and not await _call(authz, user, "edit", {"type": "job", "team": team}):
        raise PermissionError(f"not allowed to edit jobs of team {team!r}")
    rbac = ctx.registry.service("workflow_rbac")
    if rbac is None:
        return
    try:
        res = await _call(rbac.check_writes, team, statements)
    except ValueError as e:
        raise T.TemplateError(str(e)) from e
    if res is True:
        raise T.TemplateError("writes outside the team's grants")
    if res:
        raise T.TemplateError(f"writes outside the team's grants: {res}")


async def instantiate(
    ctx: Any, tpl: dict[str, Any], values: dict[str, Any], name: str, team: str | None, user: str | None
) -> dict[str, Any]:
    """Create a job from the template with the resolved values pinned as its params."""
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}", name or ""):
        raise T.TemplateError("name must be 1-128 chars of letters, digits, '_', '-', '.'")
    jobs = ctx.registry.service("jobs")
    if jobs is None:
        raise RuntimeError("jobs service is not available")
    if await _call(jobs.get_job, name) is not None:
        raise Conflict(f"job {name!r} already exists")
    await check_writes_policy(ctx, user, team, tpl["statements"])
    spec = {
        "name": name,
        "owner": user,
        "team": team,
        "description": f"Created from template {tpl['id']} v{tpl['version']}",
        "template_id": tpl["id"],
        "labels": {"template": tpl["id"]},
        "statements": tpl["statements"],
        "params": T.job_parameter_declarations(tpl["parameters"], values),
    }
    try:
        jid = await _call(jobs.create_job, spec)
    except ValueError as e:
        raise T.TemplateError(str(e)) from e
    return {
        "id": str(jid),
        "job_id": str(jid),
        "name": name,
        "template_id": tpl["id"],
        "template_version": tpl["version"],
        "params": values,
    }
