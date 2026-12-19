# ruff: noqa: E501
"""Plan a release: resolve the source to ordered DDL, simulate it against the live catalog, validate (sql_lint,
EXPLAIN only), gather per-object impact and score risk. Nothing here changes data."""

from __future__ import annotations

import copy
import inspect
import re
from collections import Counter
from typing import Any

from . import catalog as cat_mod
from . import ddl, risk, versions
from .catalog import Catalog
from .live import LiveError, live_catalog

MAX_STATEMENTS = 500
MAX_IMPACT_OBJECTS = 60
MAX_DOWNSTREAM_KEPT = 50
LINT_CHUNK = 40
DEFAULT_CATALOG = "iceberg"

_MISSING_NAME = re.compile(r"'([^']+)' does not exist", re.I)
# A parse error does not depend on schema state, so it stays an error even after earlier steps changed objects.
_SYNTAX_ERROR = re.compile(r"mismatched input|extraneous input|no viable alternative|missing .* at", re.I)
_POS = re.compile(r"^line \d+:\d+:\s*")


def _strip_pos(msg: str) -> str:
    return _POS.sub("", msg)


def _in_created(name: str, created: set[str]) -> bool:
    """`name` may be a bare schema, schema.table or a full fqn; match it to what earlier steps create."""
    return any(
        c == name or c.endswith("." + name) or c.startswith(name + ".") or name.startswith(c + ".") for c in created
    )


class PlanError(ValueError):
    """The release source cannot be turned into statements (maps to HTTP 422)."""


# ------------------------------------------------------------------ source -> statements


async def _maybe_await(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


async def _resolve_ref(
    ctx: Any, ref: Any, default_catalog: str | None, schemas: list[str] | None = None
) -> Catalog | str:
    """'live' stays the literal string; a version or an inline catalog becomes a Catalog."""
    if ref == "live":
        return "live"
    if isinstance(ref, dict) and "catalog" in ref:
        try:
            return cat_mod.normalize(ref["catalog"], default_catalog)
        except cat_mod.CatalogError as e:
            raise PlanError(str(e)) from e
    if isinstance(ref, dict) and ref.get("version") is not None:
        svc = ctx.registry.service("catalog_as_code")
        getter = getattr(svc, "get_version", None) if svc is not None else None
        try:
            if getter is not None:  # a registry service, when the feature provides one
                return cat_mod.normalize(await _maybe_await(getter(ref["version"])), default_catalog)
            return await versions.load_version(ctx, ref["version"], default_catalog, schemas)
        except versions.VersionsUnavailable as e:
            raise PlanError(str(e)) from e
        except cat_mod.CatalogError as e:
            raise PlanError(str(e)) from e
        except LookupError as e:
            raise PlanError(str(e) or f"catalog version {ref['version']!r} not found") from e
        except ValueError as e:
            raise PlanError(str(e)) from e
    raise PlanError("a catalog reference is 'live', {\"version\": id} or {\"catalog\": {...}}")


async def resolve_statements(ctx: Any, release: dict[str, Any], user: str | None) -> tuple[list[str], str]:
    """(statements, default catalog) for the release's source."""
    kind, src = release["source_kind"], release.get("source") or {}
    default_catalog = (release.get("catalog") or "").lower() or None
    if kind == "ddl":
        stmts = [str(s).strip() for s in src.get("statements") or [] if str(s).strip()]
        if not stmts and src.get("text"):
            stmts = ddl.split_statements(str(src["text"]))
        stmts = [s for s in (ddl.strip_comments(s) for s in stmts) if s]
        if not stmts:
            raise PlanError("the release has no statements")
        return stmts, default_catalog or DEFAULT_CATALOG
    if kind == "catalog_json":
        frm: Any = "live"
        to: Any = {"catalog": src.get("catalog")}
    elif kind == "diff":
        frm, to = src.get("from"), src.get("to")
    else:
        raise PlanError(f"unknown source kind {kind!r}")
    scope_hint = [str(x).lower() for x in src.get("schemas") or []] or None
    a = await _resolve_ref(ctx, frm, default_catalog, scope_hint)
    b = await _resolve_ref(ctx, to, default_catalog, scope_hint)
    if isinstance(a, str) and isinstance(b, str):
        raise PlanError("a diff needs at least one side that is not 'live'")
    other = b if isinstance(a, str) else a
    assert isinstance(other, Catalog)
    scope = sorted(other.schemas)
    if src.get("schemas"):
        scope = sorted({str(s).lower() for s in src["schemas"]} & set(scope)) or scope
    try:
        live = await live_catalog(ctx, other.name, scope, user)
    except LiveError as e:
        raise PlanError(f"cannot read the live catalog: {e}") from e
    await _hide_managed(ctx, live)  # managed MVs are changed through managed_mv, not release DDL
    cur = live if isinstance(a, str) else a
    tgt = live if isinstance(b, str) else b
    assert isinstance(cur, Catalog) and isinstance(tgt, Catalog)
    for s in list(tgt.schemas):  # restrict to the scope
        if s not in scope:
            del tgt.schemas[s]
    try:
        stmts = cat_mod.diff(cur, tgt, allow_drops=bool(src.get("allow_drops")))
    except cat_mod.CatalogError as e:
        raise PlanError(str(e)) from e
    return stmts, other.name


async def _hide_managed(ctx: Any, live: Catalog) -> None:
    svc = ctx.registry.service("managed_mv")
    if svc is None:
        return
    try:
        managed = set(await svc.managed_fqns())
    except Exception as e:
        ctx.log.warning("releases: managed_mv.managed_fqns failed: %s", e)
        return
    for sname, sch in live.schemas.items():
        for d in (sch.tables, sch.views):
            for n in [n for n in d if f"{live.name}.{sname}.{n}" in managed]:
                del d[n]


# ------------------------------------------------------------------ simulation (pure)


def _fq(cat: str, sch: str, name: str) -> str:
    return f"{cat}.{sch}.{name}"


def cols_text(cols: list[tuple[str, str]] | None) -> str:
    return "\n".join(f"{n} {t}" for n, t in cols) if cols else ""


class _Sim:
    """Mutable copy of the live catalogs that statements are replayed against."""

    def __init__(self, live: dict[str, Catalog]):
        self.cats = copy.deepcopy(live)
        self.unknown_cols: set[str] = set()
        self.created: set[str] = set()

    def schema_exists(self, cat: str, sch: str) -> bool:
        c = self.cats.get(cat)
        return bool(c and sch in c.schemas)

    def kind_of(self, fqn: str) -> str | None:
        cat, sch, name = fqn.split(".")[:3]
        s = self.cats.get(cat, Catalog(cat)).schemas.get(sch)
        if s is None:
            return None
        if name in s.tables:
            return "table"
        if name in s.views:
            return "view"
        if name in s.mvs:
            return "mv"
        return None

    def sch(self, fqn: str) -> Any:
        cat, sch = fqn.split(".")[:2]
        return self.cats.setdefault(cat, Catalog(cat)).schema(sch)

    def remove(self, fqn: str) -> None:
        name = fqn.split(".")[2]
        s = self.sch(fqn)
        s.tables.pop(name, None)
        s.views.pop(name, None)
        s.mvs.pop(name, None)
        self.unknown_cols.discard(fqn)


def analyze_steps(parsed: list[ddl.Parsed], live: dict[str, Catalog]) -> list[dict[str, Any]]:
    """Replay `parsed` against `live`; per step: {findings, exists, before, after, new}. `exists` = the object
    existed (live or from an earlier step) before this step; `new` = the step creates it."""
    sim = _Sim(live)
    out: list[dict[str, Any]] = []
    for p in parsed:
        f: list[dict[str, str]] = []

        def err(msg: str, f: list[dict[str, str]] = f) -> None:
            f.append({"severity": "error", "message": msg})

        def warn(msg: str, f: list[dict[str, str]] = f) -> None:
            f.append({"severity": "warning", "message": msg})

        for e in p.errors:
            err(e)
        a: dict[str, Any] = {"findings": f, "exists": False, "before": "", "after": "", "new": False}
        out.append(a)
        obj = p.object
        if p.kind == "other":
            warn("statement not recognised as a catalog change; it will be executed as written and cannot be "
                 "rolled back automatically")
            continue
        if not obj:
            continue
        parts = obj.split(".")
        want = 2 if p.level == "schema" else 3
        if len(parts) != want:
            err(f"{obj!r} is not fully qualified (expected {'catalog.schema' if want == 2 else 'catalog.schema.name'}); "
                "set the release catalog or qualify the name")
            continue
        if p.level == "schema":
            exists = sim.schema_exists(*parts)
            a["exists"] = exists
            if p.kind == "create_schema":
                if exists and not p.if_exists:
                    err(f"schema {obj} already exists")
                a["new"] = not exists
                sim.cats.setdefault(parts[0], Catalog(parts[0])).schema(parts[1])
                sim.created.add(obj)
            else:
                if not exists and not p.if_exists:
                    err(f"schema {obj} does not exist")
                else:
                    warn(f"drops schema {obj} and cannot be rolled back")
                sim.cats.get(parts[0], Catalog(parts[0])).schemas.pop(parts[1], None)
            continue

        cat, sch, name = parts
        kind = sim.kind_of(obj)
        a["exists"] = kind is not None
        s = sim.cats.get(cat, Catalog(cat)).schemas.get(sch)
        k = p.kind
        if k in ddl.CREATE_KINDS | ddl.REPLACE_KINDS:
            want_kind = {"create_table": "table", "create_view": "view", "replace_view": "view",
                         "create_mv": "mv", "replace_mv": "mv"}[k]
            if s is None:
                err(f"schema {cat}.{sch} does not exist (and is not created earlier in this release)")
            if kind is not None:
                a["before"] = _definition(sim, obj, kind)
                if k.startswith("create") and not p.or_replace and not p.if_exists:
                    err(f"{obj} already exists; use CREATE OR REPLACE or drop it first")
                elif kind != want_kind and not p.if_exists:
                    err(f"{obj} exists as a {kind}, not a {want_kind}")
            a["new"] = kind is None
            a["after"] = p.body or p.sql
            if s is not None and (kind is None or (kind == want_kind and p.or_replace)):
                _put(sim, obj, want_kind, p)
            sim.created.add(obj)
        elif k in ddl.DROP_KINDS:
            want_kind = {"drop_table": "table", "drop_view": "view", "drop_mv": "mv"}[k]
            if kind is None:
                if not p.if_exists:
                    err(f"{obj} does not exist (and is not created earlier in this release)")
            else:
                a["before"] = _definition(sim, obj, kind)
                if kind != want_kind:
                    err(f"{obj} is a {kind}; use DROP {'MATERIALIZED VIEW' if kind == 'mv' else kind.upper()}")
                else:
                    if want_kind == "table":
                        warn(f"drops table {obj}; its data cannot be restored by rollback")
                    sim.remove(obj)
        elif k == "rename_table":
            if kind is None:
                err(f"{obj} does not exist")
            else:
                new = p.new_name or ""
                if sim.kind_of(new) is not None:
                    err(f"{new} already exists")
                else:
                    a["before"], a["after"] = _definition(sim, obj, kind), _definition(sim, obj, kind)
                    cols = sim.sch(obj).tables.pop(name, None)
                    if cols is not None and new.count(".") == 2:
                        sim.sch(new).tables[new.split(".")[2]] = cols
                    sim.unknown_cols.discard(obj)
        else:  # column ops, data ops, alter_table, comment
            if kind is None:
                if not (p.if_exists and k in ddl.COLUMN_KINDS):
                    err(f"{obj} does not exist (and is not created earlier in this release)")
                continue
            if kind != "table" and k != "comment":
                err(f"{obj} is a {kind}; {k.replace('_', ' ')} applies to tables")
                continue
            if k in ddl.COLUMN_KINDS and kind == "table":
                _column_op(sim, obj, name, p, a, err, warn)
            elif k in ddl.DATA_KINDS and k in ("delete", "update") and not re.search(r"\bWHERE\b", p.sql, re.I):
                warn(f"{k.upper()} without WHERE touches every row of {obj}")
    return out


def _put(sim: _Sim, obj: str, kind: str, p: ddl.Parsed) -> None:
    cat, sch, name = obj.split(".")
    s = sim.sch(obj)
    for d in (s.tables, s.views, s.mvs):
        d.pop(name, None)
    if kind == "table":
        s.tables[name] = []
        sim.unknown_cols.add(obj)
    elif kind == "view":
        s.views[name] = p.body or ""
    else:
        s.mvs[name] = p.body or ""


def _definition(sim: _Sim, obj: str, kind: str) -> str:
    name = obj.split(".")[2]
    s = sim.sch(obj)
    if kind == "table":
        return cols_text(s.tables.get(name)) if obj not in sim.unknown_cols else "(columns not tracked)"
    return (s.views if kind == "view" else s.mvs).get(name, "")


def _column_op(sim: _Sim, obj: str, name: str, p: ddl.Parsed, a: dict[str, Any], err: Any, warn: Any) -> None:
    cols = sim.sch(obj).tables.get(name) or []
    tracked = obj not in sim.unknown_cols
    names = [n for n, _ in cols]
    a["before"] = cols_text(cols) if tracked else "(columns not tracked)"
    c = p.column or ""
    if p.kind == "add_column":
        if tracked and c in names:
            if not p.if_exists:
                err(f"column {c} already exists on {obj}")
        else:
            cols = [*cols, (c, (p.column_type or "").lower())]
    elif tracked and c not in names:
        if not p.if_exists:
            err(f"column {c} does not exist on {obj}")
    elif p.kind == "rename_column":
        if tracked and (p.new_column in names):
            err(f"column {p.new_column} already exists on {obj}")
        else:
            cols = [(p.new_column or n, t) if n == c else (n, t) for n, t in cols]
            warn(f"renames column {c} to {p.new_column}: queries using the old name will break")
    elif p.kind == "drop_column":
        cols = [(n, t) for n, t in cols if n != c]
        warn(f"drops column {c}: its data is not restored by rollback (the column is re-added empty)")
    elif p.kind == "alter_column_type":
        cols = [(n, (p.column_type or "").lower() if n == c else t) for n, t in cols]
    sim.sch(obj).tables[name] = cols
    a["after"] = cols_text(cols) if tracked else "(columns not tracked)"


# ------------------------------------------------------------------ validation (sql_lint)


async def validate(ctx: Any, steps: list[dict[str, Any]], default_catalog: str, user: str | None) -> str:
    """Add sql_lint diagnostics to each step's findings. Returns 'sql_lint' or 'skipped'."""
    svc = ctx.registry.service("sql_lint")
    if svc is None or ctx.trino is None:
        return "skipped"
    jobs: list[tuple[int, str, bool]] = []  # (step idx, sql, is_body)
    for i, s in enumerate(steps):
        jobs.append((i, s["sql"], False))
        if s.get("body"):
            jobs.append((i, s["body"], True))
    created_before: list[set[str]] = []
    changed_before: list[set[str]] = []
    created: set[str] = set()
    changed: set[str] = set()
    changing = ddl.CREATE_KINDS | ddl.REPLACE_KINDS | ddl.COLUMN_KINDS | {"rename_table"}
    for st in steps:
        created_before.append(set(created))
        changed_before.append(set(changed))
        if st["kind"] in ddl.CREATE_KINDS | ddl.REPLACE_KINDS and st["object_fqn"]:
            created.add(st["object_fqn"])
        if st["kind"] == "rename_table" and st.get("new_name"):
            created.add(st["new_name"])
        if st["kind"] in changing and st["object_fqn"]:
            changed.add(st["object_fqn"])
    for lo in range(0, len(jobs), LINT_CHUNK):
        chunk = jobs[lo : lo + LINT_CHUNK]
        try:
            res = await svc.check([j[1] for j in chunk], catalog=default_catalog, user=user)
        except Exception as e:  # lint must never block planning
            ctx.log.warning("releases: sql_lint failed: %s", e)
            return "skipped"
        for d in res.get("diagnostics", []):
            step_i, _, is_body = chunk[d["idx"]]
            sev, msg = d["severity"], d["message"]
            seen: set[str] = steps[step_i].setdefault("_lint_seen", set())
            if _strip_pos(msg) in seen:
                continue  # a CTAS / view body repeats the statement's own diagnostic
            seen.add(_strip_pos(msg))
            if sev == "error":
                m = _MISSING_NAME.search(msg)
                text = steps[step_i]["sql"].lower().replace('"', "")
                if m and _in_created(m.group(1).lower(), created_before[step_i]):
                    sev = "warning"
                    msg += " (created earlier in this release; not checkable until it is applied)"
                elif not _SYNTAX_ERROR.search(msg) and any(o in text for o in changed_before[step_i]):
                    sev = "warning"
                    msg += " (checked against the live schema; an earlier step of this release changes an object used here)"
                elif is_body:
                    msg = f"in the SELECT body: {msg}"
            steps[step_i]["findings"].append({"severity": sev, "message": msg, "source": "sql_lint"})
    return "sql_lint"


# ------------------------------------------------------------------ impact


async def _own_usage(ctx: Any, fqns: list[str]) -> dict[str, dict[str, Any]]:
    if not fqns:
        return {}
    rows = await ctx.db.fetch(
        "SELECT t AS fqn, count(*) FILTER (WHERE end_time >= now() - interval '7 days') AS q7, count(*) AS q30, "
        "count(DISTINCT user_name) FILTER (WHERE end_time >= now() - interval '7 days') AS u7, max(end_time) AS last_read "
        "FROM query_events, unnest(COALESCE(NULLIF(input_tables, '{}'::text[]), tables)) AS t "
        "WHERE NOT internal AND end_time >= now() - interval '30 days' AND t = ANY(%s) GROUP BY t",
        fqns,
    )
    return {r["fqn"]: r for r in rows}


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


async def gather_impact(ctx: Any, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One impact record per distinct table-level object touched by the plan."""
    by_obj: dict[str, dict[str, Any]] = {}
    for s in steps:
        o = s.get("object_fqn")
        if not o or o.count(".") != 2:
            continue
        rec = by_obj.setdefault(o, {"fqn": o, "kinds": [], "exists": s["exists"], "new": s["new"]})
        rec["kinds"].append(s["kind"])
    order = sorted(by_obj.values(), key=lambda r: (not (set(r["kinds"]) & risk.BREAKING), r["fqn"]))
    usage = await _own_usage(ctx, [r["fqn"] for r in order])
    impact_svc = ctx.registry.service("impact_analysis")
    gov = ctx.registry.service("gov_tags")
    out: list[dict[str, Any]] = []
    for n, r in enumerate(order):
        u = usage.get(r["fqn"], {})
        rec: dict[str, Any] = {
            **r, "queries_7d": int(u.get("q7") or 0), "queries_30d": int(u.get("q30") or 0),
            "users_7d": int(u.get("u7") or 0), "last_read": _iso(u.get("last_read")),
            "downstream": [], "downstream_total": 0, "consumers": [], "owners": [], "contacts": {},
        }
        if r["exists"] and impact_svc is not None and n < MAX_IMPACT_OBJECTS:
            try:
                res = await impact_svc.impact(r["fqn"], 3)
                rec["downstream_total"] = len(res["downstream"])
                rec["downstream"] = res["downstream"][:MAX_DOWNSTREAM_KEPT]
                rec["consumers"] = res["consumers"][:20]
                rec["owners"] = list(res["owners"])
            except Exception as e:  # unknown to lineage, or lineage not installed: no downstream known
                rec["impact_note"] = f"lineage impact unavailable: {type(e).__name__}"
        if r["exists"] and gov is not None and n < MAX_IMPACT_OBJECTS:
            try:
                eff = await gov.effective_contacts(r["fqn"])
                rec["contacts"] = {k: (v or {}).get("value") for k, v in eff.items() if (v or {}).get("value")}
                for who in (rec["contacts"].get("owner"),):
                    if who and who not in rec["owners"]:
                        rec["owners"].insert(0, who)
            except Exception as e:
                ctx.log.warning("releases: effective_contacts(%s) failed: %s", r["fqn"], e)
        out.append(rec)
    out.sort(key=lambda r: r["fqn"])
    return out


# ------------------------------------------------------------------ the plan


async def build_plan(ctx: Any, release: dict[str, Any], user: str | None) -> dict[str, Any]:
    stmts, default_catalog = await resolve_statements(ctx, release, user)
    if len(stmts) > MAX_STATEMENTS:
        raise PlanError(f"a release is limited to {MAX_STATEMENTS} statements (got {len(stmts)})")
    parsed = [ddl.classify(s, default_catalog) for s in stmts]
    # live state of every schema the plan touches
    scopes: dict[str, set[str]] = {}
    for p in parsed:
        if p.object and p.object.count(".") >= 1:
            parts = p.object.split(".")
            if len(parts) >= 2:
                scopes.setdefault(parts[0], set()).add(parts[1])
        if p.new_name and p.new_name.count(".") == 2:
            scopes.setdefault(p.new_name.split(".")[0], set()).add(p.new_name.split(".")[1])
    live: dict[str, Catalog] = {}
    try:
        for c, schemas in scopes.items():
            live[c] = await live_catalog(ctx, c, sorted(schemas), user)
    except LiveError as e:
        raise PlanError(f"cannot read the live catalog: {e}") from e
    ana = analyze_steps(parsed, live)
    steps: list[dict[str, Any]] = []
    for i, (p, a) in enumerate(zip(parsed, ana, strict=True)):
        steps.append({
            "idx": i, "kind": p.kind, "object_fqn": p.object, "sql": p.sql, "body": p.body, "new_name": p.new_name,
            "findings": a["findings"], "exists": a["exists"], "new": a["new"],
            "before_text": a["before"], "after_text": a["after"],
        })
    validator = await validate(ctx, steps, default_catalog, user)
    impact = await gather_impact(ctx, steps)
    imp_by = {r["fqn"]: r for r in impact}
    for s in steps:
        r = imp_by.get(s["object_fqn"] or "", {})
        level, reasons = risk.step_risk(
            s["kind"], bool(s["exists"]), int(r.get("downstream_total") or 0), int(r.get("queries_7d") or 0),
            s["kind"] in risk.IRREVERSIBLE_KINDS,
        )
        s["risk"], s["reasons"] = level, reasons
    for r in impact:
        mine = [s for s in steps if s["object_fqn"] == r["fqn"]]
        r["risk"] = risk.worst([s["risk"] for s in mine])
        r["reasons"] = sorted({x for s in mine for x in s["reasons"]})
    errors = sum(1 for s in steps for f in s["findings"] if f["severity"] == "error")
    warnings = sum(1 for s in steps for f in s["findings"] if f["severity"] == "warning")
    owners: list[str] = []
    for r in impact:
        for o in r["owners"]:
            if o not in owners:
                owners.append(o)
    summary = {
        "steps": len(steps), "by_kind": dict(Counter(s["kind"] for s in steps)), "errors": errors,
        "warnings": warnings, "objects": len(impact), "owners": owners, "validator": validator,
        "downstream_total": sum(int(r["downstream_total"]) for r in impact),
        "irreversible": sum(1 for s in steps if s["kind"] in risk.IRREVERSIBLE_KINDS),
        "default_catalog": default_catalog,
    }
    return {"steps": steps, "impact": impact, "risk": risk.worst([s["risk"] for s in steps]), "summary": summary}

