"""Live catalog -> deterministic JSON tree (one file per object).

Layout (all JSON via core.bundles.dump_json: sorted keys, indent 2, LF, trailing newline; no timestamps):

    catalog_as_code.json                      manifest: format_version + covered scope
    <catalog>/_catalog.json                   catalog-level tags/contacts (only when there are any)
    <catalog>/<schema>/_schema.json           schema + its tags/contacts
    <catalog>/<schema>/<name>.table.json      columns, partition spec, sort order, properties, comment, governance
    <catalog>/<schema>/<name>.view.json       SQL, security mode, columns, comment, governance
    <catalog>/<schema>/<name>.mv.json         managed MV: definition, refresh mode, schedule, team, governance

DDL comes from the bundle_export helpers (location and secret-looking properties stripped, comment tails removed),
managed MV physical tables are skipped exactly as bundle_export does. Nothing here writes to Trino or Postgres.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import yaml

from console_api.core.bundles import dump_json
from console_api.core.comments import strip_tail
from console_api.core.sqlsafe import quote_ident, sql_literal, validate_ident
from console_api.features.bundle_export import trino_util as tu
from console_api.features.bundle_export.providers import _PROP_RE, _split_props, clean_ddl, selected_schemas

MANIFEST = "catalog_as_code.json"
FORMAT_VERSION = 1
CONTACT_FIELDS = ("owner", "team", "oncall", "support_channel")
_CONCURRENCY = 8


class SnapshotError(Exception):
    """User-facing failure (HTTP 422)."""


# ---------------------------------------------------------------- scope
def normalize_scope(raw: dict[str, Any] | None) -> dict[str, list[str]]:
    raw = raw or {}
    try:
        cats = sorted({validate_ident(str(c)).lower() for c in raw.get("catalogs") or []})
        schemas = sorted({".".join(tu.check_schema_ref(str(s))) for s in raw.get("schemas") or []})
    except ValueError as e:
        raise SnapshotError(str(e)) from e
    return {"catalogs": cats, "schemas": [s for s in schemas if s.split(".")[0] not in cats]}


def covered_list(scope: dict[str, list[str]]) -> list[str]:
    return sorted({*scope["catalogs"], *scope["schemas"]})


def merge_covered(prev: list[str], scope: dict[str, list[str]]) -> list[str]:
    """A new export replaces what it covers and keeps the rest of the previous coverage."""
    cats = set(scope["catalogs"])
    out = {c for c in prev if c.split(".")[0] not in cats} | cats
    whole = {c for c in out if "." not in c}
    out |= {s for s in scope["schemas"] if s.split(".")[0] not in whole}
    return sorted(out)


def scope_from_covered(covered: list[str]) -> dict[str, list[str]]:
    cats = [c for c in covered if "." not in c]
    return normalize_scope({"catalogs": cats, "schemas": [c for c in covered if "." in c]})


def path_prefixes(scope: dict[str, list[str]]) -> list[str]:
    return [f"{c}/" for c in scope["catalogs"]] + [s.replace(".", "/") + "/" for s in scope["schemas"]]


def manifest_bytes(covered: list[str]) -> bytes:
    return dump_json({"format_version": FORMAT_VERSION, "covered": sorted(covered)})


# ---------------------------------------------------------------- DDL parsing
def _value(text: str) -> Any:
    t = text.strip().rstrip(",").strip()
    if t.upper().startswith("ARRAY["):
        return [m.replace("''", "'") for m in re.findall(r"'((?:[^']|'')*)'", t)] or [
            x.strip() for x in t[6:-1].split(",") if x.strip()
        ]
    if len(t) >= 2 and t[0] == "'" and t[-1] == "'":
        return t[1:-1].replace("''", "'")
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    if t.lower() in ("true", "false"):
        return t.lower() == "true"
    return t


def parse_properties(ddl: str) -> dict[str, Any]:
    """WITH (...) properties of a cleaned SHOW CREATE TABLE as a plain dict."""
    matches = list(re.finditer(r"\nWITH \(\n(.*?)\n\)\s*;?\s*$", ddl, re.S))
    if not matches:
        return {}
    out: dict[str, Any] = {}
    for entry in _split_props(matches[-1].group(1)):
        pm = _PROP_RE.match(entry)
        if not pm:
            continue
        key = pm.group(1).strip('"')
        out[key] = _value(entry.split("=", 1)[1])
    return out


_VIEW_RE = re.compile(
    r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+\S+(?:\s+COMMENT\s+'(?:[^']|'')*')?"
    r"(?:\s+SECURITY\s+(DEFINER|INVOKER))?\s+AS\s*(.*?);?\s*$",
    re.S | re.I,
)


def parse_view(ddl: str) -> dict[str, Any]:
    m = _VIEW_RE.match(ddl)
    if not m:
        return {"sql": ddl.strip().rstrip(";")}
    out: dict[str, Any] = {"sql": m.group(2).strip()}
    if m.group(1):
        out["security"] = m.group(1).upper()
    return out


# ---------------------------------------------------------------- governance
def _gov_of(row: dict[str, Any] | None) -> dict[str, Any]:
    if not row:
        return {}
    contacts = {k: row[k] for k in CONTACT_FIELDS if row.get(k) not in (None, "")}
    tags = {str(k): str(v) for k, v in (row.get("tags") or {}).items()}
    out: dict[str, Any] = {}
    if contacts:
        out["contacts"] = contacts
    if tags:
        out["tags"] = tags
    return out


async def load_governance(ctx: Any) -> dict[str, dict[str, Any]]:
    """{fqn: {contacts, tags}} from the gov_tags_export bundle provider (None-safe when gov_tags is absent)."""
    prov = ctx.registry.get("bundle_provider", "gov_tags_export")
    if prov is None:
        return {}
    try:
        files = await prov.export(ctx, None)
    except Exception:  # noqa: BLE001
        ctx.log.warning("catalog_as_code: governance export failed; tags/contacts omitted", exc_info=True)
        return {}
    out: dict[str, dict[str, Any]] = {}
    for f in files:
        if f.path.endswith("tags.json"):
            for row in json.loads(f.content):
                g = _gov_of(row)
                if g:
                    out[str(row["fqn"]).lower()] = g
    return out


def _with_gov(doc: dict[str, Any], gov: dict[str, dict[str, Any]], fqn: str) -> dict[str, Any]:
    g = gov.get(fqn)
    if g:
        doc["governance"] = g
    cols = {k[len(fqn) + 1 :]: v for k, v in gov.items() if k.startswith(fqn + ".") and "." not in k[len(fqn) + 1 :]}
    if cols:
        doc["column_governance"] = dict(sorted(cols.items()))
    return doc


# ---------------------------------------------------------------- schema reads
async def _columns(ctx: Any, c: str, s: str) -> dict[str, list[dict[str, Any]]]:
    rows = await tu.q(
        ctx,
        "SELECT table_name, column_name, data_type, is_nullable, comment "
        f"FROM {quote_ident(c)}.information_schema.columns WHERE table_schema = {sql_literal(s)} "
        "ORDER BY table_name, ordinal_position",
    )
    out: dict[str, list[dict[str, Any]]] = {}
    for name, col, typ, nullable, comment in rows:
        entry: dict[str, Any] = {"name": col, "type": typ, "nullable": str(nullable).upper() != "NO"}
        text = strip_tail(comment)
        if text:
            entry["comment"] = text
        out.setdefault(str(name), []).append(entry)
    return out


async def _table_comments(ctx: Any, c: str, s: str) -> dict[str, str]:
    rows = await tu.q(
        ctx,
        "SELECT table_name, comment FROM system.metadata.table_comments "
        f"WHERE catalog_name = {sql_literal(c)} AND schema_name = {sql_literal(s)} AND comment IS NOT NULL",
    )
    return {str(n): t for n, cm in rows if (t := strip_tail(cm))}


async def _show_create(ctx: Any, c: str, s: str, name: str, kind: str) -> str:
    ref = ".".join(quote_ident(p) for p in (c, s, name))
    if kind == "view":
        rows = await tu.q(ctx, f"SHOW CREATE VIEW {ref}")
    else:
        rows = await tu.q(ctx, f"SHOW CREATE TABLE {ref}")
    return clean_ddl(str(rows[0][0]))


async def _schema_exists(ctx: Any, c: str, s: str) -> bool:
    try:
        return bool(await tu.q(ctx, f"SHOW SCHEMAS FROM {quote_ident(c)} LIKE {sql_literal(s)}"))
    except Exception:  # noqa: BLE001
        return False


async def _snapshot_schema(
    ctx: Any, c: str, s: str, gov: dict[str, dict[str, Any]], files: dict[str, bytes], warnings: list[str],
    sem: asyncio.Semaphore, lenient: bool = False,
) -> None:
    try:
        objs = await tu.list_objects(ctx, c, s)
        cols = await _columns(ctx, c, s)
        comments = await _table_comments(ctx, c, s)
    except Exception as e:  # noqa: BLE001
        if lenient and not await _schema_exists(ctx, c, s):
            return  # dropped since the last export: drift shows its objects as removed
        raise SnapshotError(f"cannot read schema {c}.{s}: {e}") from e

    schema_doc = _with_gov({"catalog": c, "kind": "schema", "name": s}, gov, f"{c}.{s}")
    files[f"{c}/{s}/_schema.json"] = dump_json(schema_doc)

    async def one(name: str, kind: str) -> None:
        async with sem:
            try:
                ddl = await _show_create(ctx, c, s, name, kind)
            except Exception as e:  # noqa: BLE001
                warnings.append(f"{c}.{s}.{name}: {e}")
                return
        base: dict[str, Any] = {"catalog": c, "schema": s, "name": name, "kind": kind,
                                "columns": cols.get(name, [])}
        if comments.get(name):
            base["comment"] = comments[name]
        if kind == "view":
            base.update(parse_view(ddl))
        else:
            props = parse_properties(ddl)
            base["partition_spec"] = props.pop("partitioning", [])
            base["sort_order"] = props.pop("sorted_by", [])
            base["properties"] = props
        _with_gov(base, gov, f"{c}.{s}.{name}")
        files[f"{c}/{s}/{name}.{kind}.json"] = dump_json(base)

    await asyncio.gather(*(one(n, k) for n, k in objs))


async def _snapshot_mvs(
    ctx: Any, gov: dict[str, dict[str, Any]], schemas: set[tuple[str, str]], files: dict[str, bytes]
) -> None:
    prov = ctx.registry.get("bundle_provider", "managed_mv")
    mv_svc = ctx.registry.service("managed_mv")
    if prov is None:
        return
    sched = ctx.registry.service("schedules")
    for bf in await prov.export(ctx, {}):
        doc = yaml.safe_load(bf.content) or {}
        fqn = str(doc.get("fqn") or "")
        parts = fqn.split(".")
        if len(parts) != 3 or (parts[0], parts[1]) not in schemas:
            continue
        out: dict[str, Any] = {"catalog": parts[0], "schema": parts[1], "name": parts[2], "kind": "mv",
                               "definition_sql": doc.get("definition_sql")}
        for k in ("refresh_mode", "incremental_key", "owner", "team", "description", "keep_versions"):
            if doc.get(k) not in (None, ""):
                out[k] = doc[k]
        row = await mv_svc.get(fqn) if mv_svc is not None else None
        if row:
            out["depends_on"] = sorted(row.get("depends_on") or [])
            if sched is not None:
                scheds = await sched.list_for_target("mv", row["id"])
                out["schedules"] = [
                    {"cron": x["cron"], "timezone": x.get("timezone") or "UTC", "enabled": bool(x.get("enabled", True))}
                    for x in sorted(scheds, key=lambda x: str(x.get("name")))
                ]
        _with_gov(out, gov, fqn)
        files[f"{parts[0]}/{parts[1]}/{parts[2]}.mv.json"] = dump_json(out)


async def build_snapshot(
    ctx: Any, scope: dict[str, list[str]], lenient: bool = False
) -> tuple[dict[str, bytes], list[str]]:
    """Live catalog (per `scope`) -> ({path: bytes}, warnings). Excludes the manifest.

    lenient: a schema that no longer exists yields no files instead of an error (drift/diff against live)."""
    try:
        pairs = await selected_schemas(ctx, scope)
    except Exception as e:  # noqa: BLE001
        raise SnapshotError(f"cannot list schemas: {e}") from e
    gov = await load_governance(ctx)
    files: dict[str, bytes] = {}
    warnings: list[str] = []
    sem = asyncio.Semaphore(_CONCURRENCY)
    for c, s in pairs:
        await _snapshot_schema(ctx, c, s, gov, files, warnings, sem, lenient)
    for c in scope["catalogs"]:
        g = gov.get(c)
        if g:
            files[f"{c}/_catalog.json"] = dump_json({"catalog": c, "kind": "catalog", "governance": g})
    await _snapshot_mvs(ctx, gov, {(c, s) for c, s in pairs if f"{c}/{s}/_schema.json" in files}, files)
    return dict(sorted(files.items())), sorted(warnings)
