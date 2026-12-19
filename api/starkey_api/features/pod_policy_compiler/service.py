"""PolicyService: policy CRUD, validation (sqlglot + Trino EXPLAIN dry-run) and compilation to load queries."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from starkey_api.core.context import Ctx
from starkey_api.core.sqlsafe import fqn, quote_ident, sql_literal
from starkey_api.core.tags import starkey_tags

from .validate import PolicyError, check_ident, validate_expression

FEATURE_ID = "pod_policy_compiler"
SOURCE = f"starkey-{FEATURE_ID}"
CATALOG = "iceberg"

_COLS = (
    "id, tenant, schema_name, table_name, row_filter_sql, deny_columns, mask_columns, default_deny_pii, updated_at"
)


class DryRunError(PolicyError):
    """Trino rejected the compiled query."""


def normalize_policy(
    *,
    tenant: str,
    schema_name: str,
    table_name: str,
    row_filter_sql: str | None,
    deny_columns: list[str] | None,
    mask_columns: dict[str, str] | None,
    default_deny_pii: bool = False,
) -> dict[str, Any]:
    """Validate and normalize a policy. Raises PolicyError."""
    if not tenant or not tenant.strip():
        raise PolicyError("tenant must not be empty")
    check_ident(schema_name, "schema")
    check_ident(table_name, "table")
    flt = row_filter_sql.strip() if row_filter_sql and row_filter_sql.strip() else None
    deny = sorted({check_ident(c, "deny column") for c in (deny_columns or [])})
    masks = {check_ident(c, "mask column"): validate_expression(e) for c, e in (mask_columns or {}).items()}
    both = sorted(set(deny) & set(masks))
    if both:
        raise PolicyError(f"column both denied and masked: {', '.join(both)}")
    return {
        "tenant": tenant.strip(),
        "schema_name": schema_name,
        "table_name": table_name,
        "row_filter_sql": validate_expression(flt) if flt else None,
        "deny_columns": deny,
        "mask_columns": dict(sorted(masks.items())),
        "default_deny_pii": bool(default_deny_pii),
    }


def build_select(schema: str, table: str, columns: list[str], deny: set[str], masks: dict[str, str],
                 row_filter: str | None) -> str:
    """SELECT <allowed cols, mask exprs AS col> FROM iceberg.s.t WHERE <filter>. Column order is the table's."""
    parts: list[str] = []
    for c in columns:
        if c in deny:
            continue
        parts.append(f"{masks[c]} AS {quote_ident(c)}" if c in masks else quote_ident(c))
    if not parts:
        raise PolicyError(f"policy for {schema}.{table} leaves no readable columns")
    sql = f"SELECT {', '.join(parts)} FROM {fqn(CATALOG, schema, table)}"
    if row_filter:
        sql += f" WHERE {row_filter}"
    return sql


def version_of(tables: list[dict[str, Any]]) -> str:
    """sha256 over the normalized compiled policies (schema, table, select_sql), order independent."""
    norm = sorted((t["schema"], t["table"], t["select_sql"]) for t in tables)
    return hashlib.sha256(json.dumps(norm, separators=(",", ":")).encode("utf-8")).hexdigest()


def _row(r: dict[str, Any]) -> dict[str, Any]:
    out = dict(r)
    mc = out.get("mask_columns")
    if isinstance(mc, str):
        out["mask_columns"] = json.loads(mc)
    out["deny_columns"] = list(out.get("deny_columns") or [])
    return out


class PolicyService:
    def __init__(self, ctx: Ctx):
        self.ctx = ctx

    # ------------------------------------------------------------ Trino helpers
    async def _trino(self, sql: str, user: str) -> list[list[Any]]:
        if self.ctx.trino is None:
            raise PolicyError("Trino is not available")
        res = await self.ctx.trino.execute(sql, user=str(user), source=SOURCE, client_tags=starkey_tags(FEATURE_ID))
        if res.error:
            raise DryRunError(res.error.message)
        return res.rows

    async def table_columns(self, schema: str, table: str, user: str) -> list[str]:
        rows = await self._trino(
            f'SELECT column_name FROM "{CATALOG}".information_schema.columns '
            f"WHERE table_schema = {sql_literal(schema)} AND table_name = {sql_literal(table)} "
            "ORDER BY ordinal_position",
            user,
        )
        cols = [str(r[0]).lower() for r in rows]
        if not cols:
            raise DryRunError(f"table {fqn(CATALOG, schema, table)} not found or has no columns")
        return cols

    async def pii_columns(self, schema: str, table: str) -> set[str]:
        rows = await self.ctx.db.fetch(
            "SELECT column_name FROM starkey_public.gov_tags_sensitive_columns "
            "WHERE catalog = %s AND schema_name = %s AND table_name = %s AND sensitivity = 'pii'",
            CATALOG, schema, table,
        )
        return {str(r["column_name"]).lower() for r in rows if r["column_name"] != "*"}

    # ------------------------------------------------------------ compile
    async def compile_policy(self, policy: dict[str, Any], user: str, *, dry_run: bool = False) -> dict[str, Any]:
        schema, table = policy["schema_name"], policy["table_name"]
        columns = await self.table_columns(schema, table, user)
        masks = dict(policy.get("mask_columns") or {})
        deny = set(policy.get("deny_columns") or [])
        if policy.get("default_deny_pii"):
            deny |= {c for c in await self.pii_columns(schema, table) if c not in masks}
        unknown = sorted((deny | set(masks)) - set(columns))
        if unknown:
            raise PolicyError(f"unknown column(s) in {schema}.{table}: {', '.join(unknown)}")
        select_sql = build_select(schema, table, columns, deny, masks, policy.get("row_filter_sql"))
        if dry_run:
            await self._trino(f"EXPLAIN {select_sql}", user)
        return {"schema": schema, "table": table, "select_sql": select_sql}

    async def compile_tenant(self, tenant: str, user: str) -> dict[str, Any]:
        tables = [await self.compile_policy(p, user) for p in await self.list_policies(tenant)]
        return {"tenant": tenant, "policy_version": version_of(tables), "tables": tables}

    # ------------------------------------------------------------ CRUD
    async def list_policies(self, tenant: str | None = None) -> list[dict[str, Any]]:
        if tenant:
            rows = await self.ctx.db.fetch(
                f"SELECT {_COLS} FROM pod_policy_compiler_policies WHERE tenant = %s "
                "ORDER BY schema_name, table_name", tenant)
        else:
            rows = await self.ctx.db.fetch(
                f"SELECT {_COLS} FROM pod_policy_compiler_policies ORDER BY tenant, schema_name, table_name")
        return [_row(r) for r in rows]

    async def get_policy(self, policy_id: int) -> dict[str, Any] | None:
        r = await self.ctx.db.fetchrow(f"SELECT {_COLS} FROM pod_policy_compiler_policies WHERE id = %s", policy_id)
        return _row(r) if r else None

    async def upsert(self, policy: dict[str, Any], user: str, policy_id: int | None = None) -> dict[str, Any]:
        """Validate (sqlglot, then compile + EXPLAIN dry-run) and store. Raises PolicyError."""
        norm = normalize_policy(**policy)
        await self.compile_policy(norm, user, dry_run=True)
        args = (norm["tenant"], norm["schema_name"], norm["table_name"], norm["row_filter_sql"],
                norm["deny_columns"], json.dumps(norm["mask_columns"]), norm["default_deny_pii"])
        if policy_id is None:
            sql = (
                "INSERT INTO pod_policy_compiler_policies (tenant, schema_name, table_name, row_filter_sql, "
                "deny_columns, mask_columns, default_deny_pii, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, now()) "
                "ON CONFLICT (tenant, schema_name, table_name) DO UPDATE SET row_filter_sql = EXCLUDED.row_filter_sql, "
                "deny_columns = EXCLUDED.deny_columns, mask_columns = EXCLUDED.mask_columns, "
                f"default_deny_pii = EXCLUDED.default_deny_pii, updated_at = now() RETURNING {_COLS}"
            )
        else:
            sql = (
                "UPDATE pod_policy_compiler_policies SET tenant = %s, schema_name = %s, table_name = %s, "
                "row_filter_sql = %s, deny_columns = %s, mask_columns = %s::jsonb, default_deny_pii = %s, "
                f"updated_at = now() WHERE id = %s RETURNING {_COLS}"
            )
            args = (*args, policy_id)
        row = await self.ctx.db.fetchrow(sql, *args)
        if row is None:
            raise LookupError("policy not found")
        return _row(row)

    async def delete(self, policy_id: int) -> bool:
        n = await self.ctx.db.execute("DELETE FROM pod_policy_compiler_policies WHERE id = %s", policy_id)
        return bool(n)
