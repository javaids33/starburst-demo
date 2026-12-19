"""business_logic service: versioned assets, validation through sql_lint, deployment to Trino."""

from __future__ import annotations

import re
from typing import Any

from ...core.sqlsafe import split_fqn, sql_literal
from ...core.tags import source_for, starkey_tags

FEATURE_ID = "business_logic"
KINDS = ("view", "routine", "snippet")
# docs/trino-verified.md section 7: inline routines work only on the memory catalog.
ROUTINE_CATALOGS = ("memory",)
_NAME_RE = re.compile(r"^[a-z0-9_]+$")
_SNIPPET_RE = re.compile(r"^[a-z0-9_][a-z0-9_.\-]*$")
_CREATE_FN_RE = re.compile(r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\b", re.I)
_CREATE_VIEW_RE = re.compile(r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\b", re.I)


class BlError(Exception):
    """Invalid input (422)."""


class BadRequest(Exception):
    """Operation not supported for this asset (400)."""


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class ValidationFailed(Exception):
    def __init__(self, diagnostics: list[dict[str, Any]]):
        super().__init__("; ".join(d["message"] for d in diagnostics if d["severity"] == "error") or "invalid SQL")
        self.diagnostics = diagnostics


def normalize_fqname(kind: str, fqname: str) -> str:
    if kind not in KINDS:
        raise BlError(f"kind must be one of {', '.join(KINDS)}")
    name = (fqname or "").strip().lower()
    if kind == "snippet":
        if not _SNIPPET_RE.match(name):
            raise BlError(f"bad snippet name {fqname!r}")
        return name
    try:
        parts = split_fqn(name)
    except Exception as e:
        raise BlError(f"bad fqname {fqname!r}") from e
    if len(parts) != 3 or not all(_NAME_RE.match(p) for p in parts):
        raise BlError(f"{kind} fqname must be catalog.schema.name (lowercase letters, digits, underscore)")
    return ".".join(parts)


def check_sql(kind: str, sql: str) -> str:
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        raise BlError("sql is empty")
    if kind == "routine" and not _CREATE_FN_RE.match(text):
        raise BlError("a routine must be a CREATE [OR REPLACE] FUNCTION statement")
    if kind == "view" and _CREATE_VIEW_RE.match(text):
        raise BlError("a view asset holds the SELECT query only, not CREATE VIEW")
    return text


def statement(asset: dict[str, Any]) -> str:
    """The executable statement for the asset's SQL."""
    sql = asset["sql"].strip().rstrip(";")
    if asset["kind"] == "view":
        return f"CREATE OR REPLACE VIEW {asset['fqname']} AS\n{sql}"
    if asset["kind"] == "routine":
        return _CREATE_FN_RE.sub("CREATE OR REPLACE FUNCTION", sql, count=1)
    return sql


def shape(a: dict[str, Any]) -> dict[str, Any]:
    out = dict(a)
    out["deployed"] = a.get("deployed_version") is not None
    out["stale"] = out["deployed"] and a["deployed_version"] != a["current_version"]
    return out


class BusinessLogicService:
    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx

    async def get(self, ref: str | int) -> dict[str, Any] | None:
        return await get_asset(self._ctx.db, ref)

    async def deploy(self, ref: str | int, user: str | None = None) -> dict[str, Any]:
        a = await require_asset(self._ctx.db, ref)
        return await deploy_asset(self._ctx, a, user)


async def get_asset(db: Any, ref: str | int) -> dict[str, Any] | None:
    if isinstance(ref, int) or str(ref).isdigit():
        return await db.fetchrow("SELECT * FROM business_logic_assets WHERE id = %s", int(ref))
    return await db.fetchrow("SELECT * FROM business_logic_assets WHERE fqname = %s", str(ref).lower())


async def require_asset(db: Any, ref: str | int) -> dict[str, Any]:
    a = await get_asset(db, ref)
    if a is None:
        raise NotFound(str(ref))
    return a


async def create_asset(ctx: Any, spec: dict[str, Any], author: str, note: str | None = None) -> dict[str, Any]:
    kind = str(spec.get("kind") or "")
    fqname = normalize_fqname(kind, str(spec.get("fqname") or ""))
    sql = check_sql(kind, str(spec.get("sql") or ""))
    if await ctx.db.fetchrow("SELECT id FROM business_logic_assets WHERE fqname = %s", fqname):
        raise Conflict(f"asset {fqname} already exists")
    row = await ctx.db.fetchrow(
        "INSERT INTO business_logic_assets (kind, fqname, sql, current_version, owner, description) "
        "VALUES (%s, %s, %s, 1, %s, %s) RETURNING *",
        kind, fqname, sql, spec.get("owner") or author, spec.get("description"),
    )
    await ctx.db.execute(
        "INSERT INTO business_logic_versions (asset_id, version, sql, author, note) VALUES (%s, 1, %s, %s, %s)",
        row["id"], sql, author, note or spec.get("note"),
    )
    return row


async def update_asset(ctx: Any, ref: str | int, patch: dict[str, Any], author: str) -> dict[str, Any]:
    a = await require_asset(ctx.db, ref)
    if "kind" in patch and patch["kind"] != a["kind"]:
        raise BlError("kind cannot change")
    if "fqname" in patch and normalize_fqname(a["kind"], str(patch["fqname"])) != a["fqname"]:
        raise BlError("fqname cannot change")
    owner = patch.get("owner", a["owner"])
    desc = patch.get("description", a["description"])
    version = a["current_version"]
    sql = a["sql"]
    if "sql" in patch:
        new = check_sql(a["kind"], str(patch["sql"]))
        if new != a["sql"]:
            sql = new
            version = int(await ctx.db.fetchval(
                "SELECT COALESCE(MAX(version), 0) + 1 FROM business_logic_versions WHERE asset_id = %s", a["id"]))
            await ctx.db.execute(
                "INSERT INTO business_logic_versions (asset_id, version, sql, author, note) "
                "VALUES (%s, %s, %s, %s, %s)",
                a["id"], version, sql, author, patch.get("note"),
            )
    return await ctx.db.fetchrow(
        "UPDATE business_logic_assets SET sql = %s, current_version = %s, owner = %s, description = %s "
        "WHERE id = %s RETURNING *",
        sql, version, owner, desc, a["id"],
    )


async def _lint(ctx: Any, a: dict[str, Any]) -> dict[str, Any]:
    lint = ctx.registry.get("service", "sql_lint")
    if lint is None:
        raise BadRequest("sql_lint is not available")
    parts = a["fqname"].split(".")
    catalog, schema = (parts[0], parts[1]) if a["kind"] != "snippet" else (None, None)
    return await lint.check([statement(a)], catalog=catalog, schema=schema)


async def validate_asset(ctx: Any, a: dict[str, Any]) -> dict[str, Any]:
    if a["kind"] == "routine":
        # EXPLAIN (TYPE VALIDATE) rejects CREATE FUNCTION ("Unsupported node type"); Trino checks it on deploy,
        # and CREATE OR REPLACE is atomic so a bad routine never replaces a good one.
        note = {"idx": 0, "severity": "info", "line": 1, "col": 1,
                "message": "routines are checked by Trino when deployed"}
        return {"ok": True, "diagnostics": [note], "io": [{"idx": 0, "reads": [], "writes": None}]}
    res = await _lint(ctx, a)
    ok = not any(d["severity"] == "error" for d in res["diagnostics"])
    return {"ok": ok, "diagnostics": res["diagnostics"], "io": res["io"]}


async def dependencies(ctx: Any, a: dict[str, Any]) -> dict[str, Any]:
    if a["kind"] == "routine":
        return {"reads": [], "writes": None}
    lint = ctx.registry.get("service", "sql_lint")
    if lint is None:
        raise BadRequest("sql_lint is not available")
    parts = a["fqname"].split(".")
    catalog, schema = (parts[0], parts[1]) if a["kind"] != "snippet" else (None, None)
    # views: analyse the SELECT itself so CREATE VIEW's own target is not listed as a write
    io = await lint.io(a["sql"], catalog=catalog, schema=schema)
    return {"reads": sorted(io.get("reads") or []), "writes": io.get("writes")}


async def deploy_asset(ctx: Any, a: dict[str, Any], user: str | None = None, *, check: bool = True) -> dict[str, Any]:
    if a["kind"] == "snippet":
        raise BadRequest("snippets are not deployable")
    parts = a["fqname"].split(".")
    if a["kind"] == "routine" and parts[0] not in ROUTINE_CATALOGS:
        raise BadRequest(
            f"routines are supported only in the {'/'.join(ROUTINE_CATALOGS)} catalog (see docs/trino-verified.md)"
        )
    if check:
        res = await validate_asset(ctx, a)
        if not res["ok"]:
            raise ValidationFailed(res["diagnostics"])
    stmts = [statement(a)]
    if a["kind"] == "view" and a.get("description"):
        stmts.append(f"COMMENT ON VIEW {a['fqname']} IS {sql_literal(a['description'])}")
    for s in stmts:
        await ctx.trino.execute_checked(
            s, user=user or ctx.settings.trino_user, source=source_for(FEATURE_ID),
            client_tags=starkey_tags(FEATURE_ID), catalog=parts[0], schema=parts[1],
        )
    row = await ctx.db.fetchrow(
        "UPDATE business_logic_assets SET deployed_version = %s WHERE id = %s RETURNING *",
        a["current_version"], a["id"],
    )
    return row


async def list_versions(db: Any, asset_id: int) -> list[dict[str, Any]]:
    return await db.fetch(
        "SELECT asset_id, version, sql, author, ts, note FROM business_logic_versions "
        "WHERE asset_id = %s ORDER BY version DESC", asset_id)
