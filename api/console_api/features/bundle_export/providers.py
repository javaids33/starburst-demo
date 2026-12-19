"""Built-in bundle providers: 'schemas' (20), 'ddl' (30), 'comments' (35).

Selection (dict): {"catalogs": [...], "schemas": ["<catalog>.<schema>", ...]}; catalogs expand to all their schemas.
Files: schemas/<c>/<s>.sql, ddl/<c>/<s>/<object>.sql, comments/<c>/<s>/<object>.sql (one statement per line).
DDL never includes data, storage locations, comment tails, managed_mv objects or secret-looking properties.
"""

from __future__ import annotations

import re
from typing import Any

from console_api.core.bundles import ApplyResult, BundleFile, PlanItem
from console_api.core.comments import strip_tail
from console_api.core.sqlsafe import quote_ident, sql_literal, validate_ident

from . import trino_util as tu

LOCATION_KEYS = {"location", "external_location", "metadata_location", "s3_location"}
_SECRET_KEY_RE = re.compile(r"(password|secret|token|credential|access_key|api_key|private_key)", re.I)
_COMMENT_RE = re.compile(r"COMMENT\s+'((?:[^']|'')*)'")
_PROP_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_.]*|\"[^\"]+\")\s*=")


def selected_schemas_sync(selection: Any, catalog_schemas: dict[str, list[str]]) -> list[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for c, schemas in catalog_schemas.items():
        out.update((c, s) for s in schemas)
    for ref in (selection or {}).get("schemas") or []:
        out.add(tu.check_schema_ref(str(ref)))
    return sorted(out)


async def selected_schemas(ctx: Any, selection: Any) -> list[tuple[str, str]]:
    sel = selection if isinstance(selection, dict) else {}
    expanded: dict[str, list[str]] = {}
    for c in sel.get("catalogs") or []:
        c = validate_ident(str(c)).lower()
        expanded[c] = await tu.list_schemas(ctx, c)
    return selected_schemas_sync(sel, expanded)


def _strip_comment_tails(sql: str) -> str:
    def sub(m: re.Match[str]) -> str:
        text = strip_tail(m.group(1).replace("''", "'"))
        if not text:
            return ""
        return "COMMENT '" + text.replace("'", "''") + "'"

    return re.sub(r"[ \t]+(?=\n)", "", _COMMENT_RE.sub(sub, sql))


def _split_props(body: str) -> list[str]:
    """Property entries of a WITH (...) body; an entry starts at a line beginning with `key =`."""
    entries: list[str] = []
    for line in body.split("\n"):
        if _PROP_RE.match(line) or not entries:
            entries.append(line)
        else:
            entries[-1] += "\n" + line
    return entries


def _strip_properties(sql: str) -> str:
    matches = list(re.finditer(r"\nWITH \(\n(.*?)\n\)\s*$", sql, re.S))
    if not matches:
        return sql
    m = matches[-1]
    keep: list[str] = []
    for entry in _split_props(m.group(1)):
        pm = _PROP_RE.match(entry)
        key = pm.group(1).strip('"').lower() if pm else ""
        if key in LOCATION_KEYS or _SECRET_KEY_RE.search(key):
            continue
        keep.append(entry.rstrip().rstrip(","))
    head = sql[: m.start()]
    if not keep:
        return head
    return head + "\nWITH (\n" + ",\n".join(keep) + "\n)"


def clean_ddl(sql: str) -> str:
    """Normalise SHOW CREATE output: LF endings, no location/secret properties, no comment tails."""
    sql = sql.replace("\r\n", "\n").rstrip().rstrip(";")
    if re.match(r"\s*CREATE\s+(OR REPLACE\s+)?(TABLE|MATERIALIZED VIEW)", sql, re.I):
        sql = _strip_properties(sql)
    return _strip_comment_tails(sql) + ";\n"


async def _show_create(ctx: Any, catalog: str, schema: str, name: str, kind: str) -> str:
    ref = ".".join(quote_ident(p) for p in (catalog, schema, name))
    if kind == "view":
        rows = await tu.q(ctx, f"SHOW CREATE VIEW {ref}")
    else:
        try:
            rows = await tu.q(ctx, f"SHOW CREATE TABLE {ref}")
        except Exception:  # noqa: BLE001 - native materialized views report as tables
            rows = await tu.q(ctx, f"SHOW CREATE MATERIALIZED VIEW {ref}")
    return str(rows[0][0])


async def _exists(ctx: Any, catalog: str, schema: str, name: str | None = None) -> bool:
    if name is None:
        rows = await tu.q(ctx, f"SHOW SCHEMAS FROM {quote_ident(catalog)} LIKE {sql_literal(schema)}")
    else:
        rows = await tu.q(
            ctx,
            f"SELECT 1 FROM {quote_ident(catalog)}.information_schema.tables "
            f"WHERE table_schema = {sql_literal(schema)} AND table_name = {sql_literal(name)}",
        )
    return bool(rows)


def _by_prefix(files: dict[str, bytes], prefix: str) -> list[tuple[str, str]]:
    return [(p, files[p].decode("utf-8")) for p in sorted(files) if p.startswith(prefix)]


def _statements(text: str) -> list[str]:
    return [s for s in (x.strip() for x in text.split(";\n")) if s]


class SchemasProvider:
    id = "schemas"
    order = 20

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        return [
            BundleFile(f"schemas/{c}/{s}.sql", f"CREATE SCHEMA IF NOT EXISTS {c}.{s};\n".encode())
            for c, s in await selected_schemas(ctx, selection)
        ]

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        items = []
        for path, text in _by_prefix(files, "schemas/"):
            c, s = path[len("schemas/") : -len(".sql")].split("/", 1)
            exists = await _exists(ctx, c, s)
            items.append(
                PlanItem(
                    item_id=path, provider=self.id, kind="schema", name=f"{c}.{s}",
                    action="noop" if exists else "create", payload={"sql": _statements(text)},
                )
            )
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        return await _run_sql(ctx, item.payload.get("sql") or [])


class DdlProvider:
    id = "ddl"
    order = 30

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        out: list[BundleFile] = []
        for c, s in await selected_schemas(ctx, selection):
            for name, kind in await tu.list_objects(ctx, c, s):
                ddl = clean_ddl(await _show_create(ctx, c, s, name, kind))
                out.append(BundleFile(f"ddl/{c}/{s}/{name}.sql", ddl.encode("utf-8")))
        return out

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        items = []
        for path, text in _by_prefix(files, "ddl/"):
            parts = path[len("ddl/") : -len(".sql")].split("/")
            if len(parts) != 3:
                items.append(PlanItem(path, self.id, "file", path, "blocked", warnings=["unexpected path"]))
                continue
            c, s, name = parts
            exists = await _exists(ctx, c, s, name)
            kind = "view" if re.match(r"\s*CREATE.*VIEW", text, re.I) else "table"
            items.append(
                PlanItem(
                    item_id=path, provider=self.id, kind=kind,
                    name=f"{c}.{s}.{name}", action="noop" if exists else "create",
                    summary="exists; existing objects are never altered" if exists else "",
                    payload={"sql": _statements(text)},
                )
            )
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        return await _run_sql(ctx, item.payload.get("sql") or [])


class CommentsProvider:
    id = "comments"
    order = 35

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        out: list[BundleFile] = []
        for c, s in await selected_schemas(ctx, selection):
            objs = dict(await tu.list_objects(ctx, c, s))
            lines: dict[str, list[str]] = {}
            trows = await tu.q(
                ctx,
                "SELECT table_name, comment FROM system.metadata.table_comments "
                f"WHERE catalog_name = {sql_literal(c)} AND schema_name = {sql_literal(s)} AND comment IS NOT NULL "
                "ORDER BY table_name",
            )
            for name, comment in trows:
                text = strip_tail(comment)
                if name in objs and text:
                    kw = "VIEW" if objs[name] == "view" else "TABLE"
                    lines.setdefault(name, []).append(
                        f"COMMENT ON {kw} {c}.{s}.{name} IS {sql_literal(text)}"
                    )
            crows = await tu.q(
                ctx,
                f"SELECT table_name, column_name, comment FROM {quote_ident(c)}.information_schema.columns "
                f"WHERE table_schema = {sql_literal(s)} AND comment IS NOT NULL ORDER BY table_name, ordinal_position",
            )
            for name, col, comment in crows:
                text = strip_tail(comment)
                if name in objs and text:
                    lines.setdefault(name, []).append(
                        f'COMMENT ON COLUMN {c}.{s}.{name}.{quote_ident(col)} IS {sql_literal(text)}'
                    )
            for name in sorted(lines):
                body = ";\n".join(lines[name]) + ";\n"
                out.append(BundleFile(f"comments/{c}/{s}/{name}.sql", body.encode("utf-8")))
        return out

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        items = []
        for path, text in _by_prefix(files, "comments/"):
            parts = path[len("comments/") : -len(".sql")].split("/")
            if len(parts) != 3:
                items.append(PlanItem(path, self.id, "file", path, "blocked", warnings=["unexpected path"]))
                continue
            c, s, name = parts
            if await _exists(ctx, c, s, name):
                items.append(
                    PlanItem(path, self.id, "comment", f"{c}.{s}.{name}", "update", payload={"sql": _statements(text)})
                )
            else:
                items.append(
                    PlanItem(path, self.id, "comment", f"{c}.{s}.{name}", "blocked",
                             warnings=["object does not exist yet; apply ddl first"])
                )
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        return await _run_sql(ctx, item.payload.get("sql") or [])


async def _run_sql(ctx: Any, statements: list[str]) -> ApplyResult:
    done: list[str] = []
    for sql in statements:
        try:
            await ctx.trino.execute_checked(sql, source=tu.SOURCE)
        except Exception as e:  # noqa: BLE001
            return ApplyResult("failed", str(e), done)
        done.append(sql)
    return ApplyResult("ok", sql=done)


BUILTIN = (SchemasProvider, DdlProvider, CommentsProvider)
