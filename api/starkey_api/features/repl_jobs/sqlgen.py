"""Pure SQL builders for replication runs (unit-tested for exact text)."""

from __future__ import annotations

from typing import Any

from ...core.sqlsafe import qualified, quote_ident, sql_literal


def src_ref(job: dict[str, Any]) -> str:
    return qualified(job["source_catalog"], job["src_schema"], job["src_table"])


def target_ref(job: dict[str, Any]) -> str:
    return qualified(job["target_catalog"], job["target_schema"], job["target_table"])


def staging_name(job: dict[str, Any]) -> str:
    return f"{job['target_table']}__staging"


def staging_ref(job: dict[str, Any]) -> str:
    return qualified(job["target_catalog"], job["target_schema"], staging_name(job))


def columns_sql(catalog: str, schema: str, table: str) -> str:
    return (
        f"SELECT column_name, data_type FROM {quote_ident(catalog)}.information_schema.columns "
        f"WHERE table_schema = {sql_literal(schema)} AND table_name = {sql_literal(table)} ORDER BY ordinal_position"
    )


def table_exists_sql(catalog: str, schema: str, table: str) -> str:
    return (
        f"SELECT 1 FROM {quote_ident(catalog)}.information_schema.tables "
        f"WHERE table_schema = {sql_literal(schema)} AND table_name = {sql_literal(table)}"
    )


def create_schema_sql(job: dict[str, Any]) -> str:
    return f"CREATE SCHEMA IF NOT EXISTS {quote_ident(job['target_catalog'])}.{quote_ident(job['target_schema'])}"


def create_target_sql(job: dict[str, Any]) -> str:
    return f"CREATE TABLE {target_ref(job)} WITH (format_version = 2) AS SELECT * FROM {src_ref(job)} WITH NO DATA"


def max_cursor_sql(job: dict[str, Any]) -> str:
    return f"SELECT CAST(max({quote_ident(job['cursor_column'])}) AS varchar) FROM {src_ref(job)}"


def cursor_literal(value: str, data_type: str | None) -> str:
    """Render a stored watermark (text) as a literal matching the cursor column type."""
    t = (data_type or "").lower()
    if t.startswith("timestamp"):
        return f"TIMESTAMP {sql_literal(value)}"
    if t == "date":
        return f"DATE {sql_literal(value)}"
    if t in ("tinyint", "smallint", "integer", "bigint", "real", "double") or t.startswith("decimal"):
        float(value)  # raises on junk so a corrupt watermark cannot inject SQL
        return value
    return sql_literal(value)


def lower_bound(job: dict[str, Any], watermark: str | None, data_type: str | None) -> str | None:
    """Expression for the exclusive lower bound (watermark minus lookback), or None for no bound."""
    if watermark is None:
        return None
    lit = cursor_literal(watermark, data_type)
    lb = int(job.get("lookback_seconds") or 0)
    if not lb:
        return lit
    t = (data_type or "").lower()
    if t.startswith("timestamp"):
        return f"{lit} - INTERVAL '{lb}' SECOND"
    if t == "date":
        return f"{lit} - INTERVAL '{max(1, -(-lb // 86400))}' DAY"
    if t in ("tinyint", "smallint", "integer", "bigint", "real", "double") or t.startswith("decimal"):
        return f"{lit} - {lb}"
    return lit


def window_where(job: dict[str, Any], watermark: str | None, new_wm: str, data_type: str | None) -> str:
    cur = quote_ident(job["cursor_column"])
    parts = []
    lo = lower_bound(job, watermark, data_type)
    if lo is not None:
        parts.append(f"{cur} > {lo}")
    parts.append(f"{cur} <= {cursor_literal(new_wm, data_type)}")
    return " AND ".join(parts)


def source_window_sql(job: dict[str, Any], cols: list[str], where: str) -> str:
    sel = ", ".join(quote_ident(c) for c in cols)
    return f"SELECT {sel} FROM {src_ref(job)} WHERE {where}"


def count_window_sql(job: dict[str, Any], where: str) -> str:
    return f"SELECT count(*) FROM {src_ref(job)} WHERE {where}"


def merge_sql(job: dict[str, Any], cols: list[str], where: str) -> str:
    pks = list(job["pk_columns"])
    on = " AND ".join(f"t.{quote_ident(p)} = s.{quote_ident(p)}" for p in pks)
    sets = ", ".join(f"{quote_ident(c)} = s.{quote_ident(c)}" for c in cols if c not in pks)
    ins_cols = ", ".join(quote_ident(c) for c in cols)
    ins_vals = ", ".join(f"s.{quote_ident(c)}" for c in cols)
    matched = f" WHEN MATCHED THEN UPDATE SET {sets}" if sets else ""
    return (
        f"MERGE INTO {target_ref(job)} t USING ({source_window_sql(job, cols, where)}) s ON {on}"
        f"{matched} WHEN NOT MATCHED THEN INSERT ({ins_cols}) VALUES ({ins_vals})"
    )


def full_statements(job: dict[str, Any]) -> list[str]:
    """CTAS staging, DELETE target, INSERT from staging, DROP staging (non-atomic)."""
    return [
        f"CREATE TABLE {staging_ref(job)} WITH (format_version = 2) AS SELECT * FROM {src_ref(job)}",
        f"DELETE FROM {target_ref(job)}",
        f"INSERT INTO {target_ref(job)} SELECT * FROM {staging_ref(job)}",
        f"DROP TABLE IF EXISTS {staging_ref(job)}",
    ]


def drop_staging_sql(job: dict[str, Any]) -> str:
    return f"DROP TABLE IF EXISTS {staging_ref(job)}"
