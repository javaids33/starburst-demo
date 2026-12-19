"""Pure SQL builders for CDC batches (unit-tested for exact text).

The topic is read through a Trino kafka catalog using only the connector's internal columns
(`_partition_id`, `_partition_offset`, `_message`, `_key`), so no table-description file is needed: the
Debezium JSON envelope is decoded here and every value is cast to the TARGET column type.

Debezium encodings handled (the connectors this feature registers use `time.precision.mode=connect` and
`decimal.handling.mode=string`, see connect.py):
- envelope with or without `schemas.enable` (`{"payload": {...}}` or the bare envelope);
- op: c (insert), r (snapshot read), u (update) -> upsert; d (delete) -> delete; t (truncate) and tombstones ignored;
- date = days since epoch, timestamp = epoch millis, time = millis since midnight, timestamptz = ISO-8601 string,
  bytes = base64, decimal = string, json = string.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from ...core.sqlsafe import quote_ident, sql_literal

TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,248}$")
_TYPE_RE = re.compile(r"^[a-z0-9_(), ]+$")
_INT_TYPES = ("tinyint", "smallint", "integer", "bigint")
UPSERT_OPS = ("c", "r", "u")
DELETE_OP = "d"
OP_COL = "__op"


def quote_name(name: str) -> str:
    """Quote any identifier (topic table names contain dots)."""
    return '"' + str(name).replace('"', '""') + '"'


def topic_table_parts(topic: str) -> tuple[str, str]:
    """How the Trino kafka connector names a topic listed in `kafka.table-names` without a description file.

    Verified on Trino 484: `a.b` -> schema `a`, table `b`; anything else (`plain`, `shop.public.orders`)
    -> schema `default`, table = the topic name.
    """
    parts = topic.split(".")
    if len(parts) == 2:
        return parts[0], parts[1]
    return "default", topic


def topic_ref(catalog: str, topic: str) -> str:
    schema, table = topic_table_parts(topic)
    return f"{quote_ident(catalog)}.{quote_name(schema)}.{quote_name(table)}"


def _path(col: str) -> str:
    quote_ident(col)  # validates: no quotes or brackets can reach the JSON path
    return sql_literal(f'$["{col}"]')


# ---------------------------------------------------------------- offsets


def _check_offsets(d: Mapping[int, int]) -> dict[int, int]:
    return {int(p): int(o) for p, o in d.items()}


def pending_predicate(stored: Mapping[int, int]) -> str:
    """Messages after the stored (inclusive, committed) offsets; partitions never seen are read from the start."""
    stored = _check_offsets(stored)
    if not stored:
        return "TRUE"
    parts = [f"(_partition_id = {p} AND _partition_offset > {o})" for p, o in sorted(stored.items())]
    known = ", ".join(str(p) for p in sorted(stored))
    parts.append(f"_partition_id NOT IN ({known})")
    return " OR ".join(parts)


def window_predicate(lower: Mapping[int, int], upper: Mapping[int, int]) -> str:
    """Closed batch window: lower (exclusive, -1 = from the start) < offset <= upper, per partition."""
    lower, upper = _check_offsets(lower), _check_offsets(upper)
    if not upper:
        return "FALSE"
    return " OR ".join(
        f"(_partition_id = {p} AND _partition_offset > {lower.get(p, -1)} AND _partition_offset <= {hi})"
        for p, hi in sorted(upper.items())
    )


def probe_sql(topic: str, catalog: str, stored: Mapping[int, int]) -> str:
    """Per partition: newest offset, oldest pending offset, pending message count, oldest pending timestamp."""
    return (
        f"SELECT _partition_id, max(_partition_offset), min(_partition_offset), count(*), min(_timestamp) "
        f"FROM {topic_ref(catalog, topic)} WHERE {pending_predicate(stored)} "
        f"GROUP BY _partition_id ORDER BY _partition_id"
    )


def batch_upper(stored: Mapping[int, int], probe_rows: Sequence[Sequence[object]], max_batch: int) -> dict[int, int]:
    """Upper bound per partition for this batch: newest offset, capped at max_batch offsets past the stored one."""
    out: dict[int, int] = {}
    for row in probe_rows:
        p, hi, lo = int(row[0]), int(row[1]), int(row[2])  # type: ignore[call-overload]
        base = int(stored.get(p, lo - 1))
        out[p] = min(hi, base + max(1, int(max_batch)))
    return out


# ---------------------------------------------------------------- value decoding


def _check_type(data_type: str) -> str:
    t = data_type.strip().lower()
    if not _TYPE_RE.match(t):
        raise ValueError(f"unsupported column type for CDC decoding: {data_type!r}")
    return t


def decode_expr(v: str, j: str, data_type: str) -> str:
    """Expression turning a Debezium JSON value into `data_type`.

    v: varchar expression (json_extract_scalar of the field), j: json expression (json_extract of the field).
    """
    t = _check_type(data_type)
    num = f"regexp_like({v}, '^-?[0-9]+$')"
    if t == "boolean" or t in _INT_TYPES or t in ("real", "double") or t.startswith("decimal"):
        return f"CAST({v} AS {t})"
    if t.startswith("varchar") or t.startswith("char"):
        return f"CAST(coalesce({v}, json_format({j})) AS {t})"
    if t == "date":
        return (f"CASE WHEN {num} THEN date_add('day', CAST({v} AS bigint), DATE '1970-01-01') "
                f"ELSE CAST({v} AS date) END")
    if t.startswith("timestamp") and t.endswith("with time zone"):
        return (f"CAST(CASE WHEN {num} THEN from_unixtime_nanos(CAST({v} AS bigint) * 1000000) "
                f"ELSE from_iso8601_timestamp_nanos({v}) END AS {t})")
    if t.startswith("timestamp"):
        return (f"CASE WHEN {num} THEN CAST(from_unixtime_nanos(CAST({v} AS bigint) * 1000000) AT TIME ZONE 'UTC' "
                f"AS {t}) "
                f"ELSE CAST(replace(replace({v}, 'T', ' '), 'Z', '') AS {t}) END")
    if t.startswith("time"):
        return (f"CASE WHEN {num} THEN CAST(date_add('millisecond', CAST({v} AS bigint), TIME '00:00:00.000') "
                f"AS {t}) ELSE CAST({v} AS {t}) END")
    if t == "varbinary":
        return f"from_base64({v})"
    if t == "uuid":
        return f"CAST({v} AS uuid)"
    if t == "json":
        return f"coalesce(try(json_parse({v})), {j})"
    return f"CAST({j} AS {t})"


def _field(obj: str, col: str) -> tuple[str, str]:
    p = _path(col)
    return f"json_extract_scalar({obj}, {p})", f"json_extract({obj}, {p})"


# ---------------------------------------------------------------- MERGE


def source_sql(topic: str, catalog: str, columns: Sequence[tuple[str, str]], pk_columns: Sequence[str],
               window: str) -> str:
    """Latest change per primary key inside the window (dedupe by offset), decoded to target types, plus __op."""
    types = dict(columns)
    for p in pk_columns:
        if p not in types:
            raise ValueError(f"pk column {p!r} is not a target column")
    pk_alias = [f'"__pk{i}"' for i in range(len(pk_columns))]
    # L1: raw envelope and key (with or without the schemas.enable wrapper)
    l1 = ("SELECT _partition_id AS \"__partition\", _partition_offset AS \"__offset\", "
          "coalesce(json_extract(_message, '$.payload'), json_extract(_message, '$')) AS \"__env\", "
          "coalesce(json_extract(_key, '$.payload'), json_extract(_key, '$')) AS \"__key\" "
          f"FROM {topic_ref(catalog, topic)} WHERE {window}")
    # L2: op and row image (before for deletes, after otherwise)
    l2 = ("SELECT \"__partition\", \"__offset\", \"__key\", json_extract_scalar(\"__env\", '$.op') AS \"__op\", "
          "CASE WHEN json_extract_scalar(\"__env\", '$.op') = 'd' THEN json_extract(\"__env\", '$.before') "
          "ELSE json_extract(\"__env\", '$.after') END AS \"__row\" "
          f"FROM ({l1}) r")
    # L3: decoded primary key (row image first, message key as fallback for deletes)
    pk_exprs = []
    for p, alias in zip(pk_columns, pk_alias, strict=True):
        rv, rj = _field('"__row"', p)
        kv, _ = _field('"__key"', p)
        pk_exprs.append(f"{decode_expr(f'coalesce({rv}, {kv})', rj, types[p])} AS {alias}")
    ops = ", ".join(sql_literal(o) for o in (*UPSERT_OPS, DELETE_OP))
    l3 = f"SELECT e.*, {', '.join(pk_exprs)} FROM ({l2}) e WHERE \"__op\" IN ({ops})"
    # L4: newest event per key (a key always maps to one partition; offset is the order)
    part = ", ".join(pk_alias)
    not_null = " AND ".join(f"{a} IS NOT NULL" for a in pk_alias)
    l4 = (f"SELECT k.*, row_number() OVER (PARTITION BY {part} ORDER BY \"__offset\" DESC, \"__partition\" DESC) "
          f"AS \"__rn\" FROM ({l3}) k WHERE {not_null}")
    # L5: target-typed columns
    sel = []
    for name, dtype in columns:
        if name in pk_columns:
            sel.append(f"{pk_alias[list(pk_columns).index(name)]} AS {quote_ident(name)}")
        else:
            v, j = _field('"__row"', name)
            sel.append(f"{decode_expr(v, j, dtype)} AS {quote_ident(name)}")
    sel.append(f'"__op" AS "{OP_COL}"')
    return f"SELECT {', '.join(sel)} FROM ({l4}) d WHERE \"__rn\" = 1"


def merge_sql(target: str, topic: str, catalog: str, columns: Sequence[tuple[str, str]],
              pk_columns: Sequence[str], window: str) -> str:
    """MERGE: matched+delete -> DELETE; matched -> UPDATE; not matched and not delete -> INSERT."""
    names = [c for c, _ in columns]
    on = " AND ".join(f"t.{quote_ident(p)} = s.{quote_ident(p)}" for p in pk_columns)
    sets = ", ".join(f"{quote_ident(c)} = s.{quote_ident(c)}" for c in names if c not in pk_columns)
    ins_cols = ", ".join(quote_ident(c) for c in names)
    ins_vals = ", ".join(f"s.{quote_ident(c)}" for c in names)
    update = f" WHEN MATCHED THEN UPDATE SET {sets}" if sets else ""
    return (
        f"MERGE INTO {target} t USING ({source_sql(topic, catalog, columns, pk_columns, window)}) s ON {on}"
        f" WHEN MATCHED AND s.\"{OP_COL}\" = 'd' THEN DELETE{update}"
        f" WHEN NOT MATCHED AND s.\"{OP_COL}\" <> 'd' THEN INSERT ({ins_cols}) VALUES ({ins_vals})"
    )


# ---------------------------------------------------------------- target


def target_ref(target_fqn: str) -> str:
    from ...core.sqlsafe import split_fqn

    parts = split_fqn(target_fqn)
    if len(parts) != 3:
        raise ValueError(f"target_fqn must be catalog.schema.table: {target_fqn!r}")
    return ".".join(quote_ident(p) for p in parts)


def columns_sql(catalog: str, schema: str, table: str) -> str:
    return (
        f"SELECT column_name, data_type FROM {quote_ident(catalog)}.information_schema.columns "
        f"WHERE table_schema = {sql_literal(schema)} AND table_name = {sql_literal(table)} ORDER BY ordinal_position"
    )


def create_schema_sql(catalog: str, schema: str) -> str:
    return f"CREATE SCHEMA IF NOT EXISTS {quote_ident(catalog)}.{quote_ident(schema)}"


def create_target_sql(target_fqn: str, source_fqn: str) -> str:
    return (f"CREATE TABLE {target_ref(target_fqn)} WITH (format_version = 2) "
            f"AS SELECT * FROM {target_ref(source_fqn)} WITH NO DATA")


def topic_exists_sql(catalog: str, topic: str) -> str:
    schema, table = topic_table_parts(topic)
    return (f"SELECT 1 FROM {quote_ident(catalog)}.information_schema.tables "
            f"WHERE table_schema = {sql_literal(schema)} AND table_name = {sql_literal(table)}")
