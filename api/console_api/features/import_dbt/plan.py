# ruff: noqa: E501
"""Pure planner: dbt compiled manifest.json -> Trino Console objects (managed MVs, jobs, check jobs) and a DAG.

Not a dbt runtime: no Jinja, macros or packages are evaluated. Only what `dbt compile` already rendered into
`compiled_code` (`compiled_sql` in older schemas) is used.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from sqlglot import exp

from ...core.sqlsafe import fqn as make_fqn
from ...core.sqlsafe import sql_literal, validate_ident

RESOURCE_TYPES = ("model", "seed", "test")
MATERIALIZATIONS = {
    "table": "table",
    "materialized_view": "table",
    "view": "view",
    "incremental": "incremental",
    "ephemeral": "ephemeral",
}
_THRESHOLD_RE = re.compile(r"^\s*(>=|<=|!=|<>|==|=|>|<)\s*(\d+)\s*$")
JOB_NAME_MAX = 128


class PlanError(ValueError):
    """The manifest cannot be imported (HTTP 422)."""


@dataclass
class Plan:
    project: str
    schema_version: str | None
    dag_name: str
    nodes: list[dict[str, Any]]
    edges: list[dict[str, str]]
    dag_nodes: list[dict[str, Any]]
    dag_edges: list[dict[str, str]]
    mvs: list[dict[str, Any]] = field(default_factory=list)
    jobs: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        by_action: dict[str, int] = {}
        for n in self.nodes:
            by_action[n["action"]] = by_action.get(n["action"], 0) + 1
        return {
            "nodes": len(self.nodes), "edges": len(self.edges), "managed_mvs": len(self.mvs),
            "jobs": len(self.jobs), "dag_nodes": len(self.dag_nodes), "dag_edges": len(self.dag_edges),
            "by_action": by_action, "warnings": len(self.warnings),
        }

    def public(self) -> dict[str, Any]:
        return {
            "project": self.project,
            "schema_version": self.schema_version,
            "dag_name": self.dag_name,
            "nodes": self.nodes,
            "edges": self.edges,
            "dag": {"nodes": self.dag_nodes, "edges": self.dag_edges},
            "summary": self.summary(),
            "warnings": self.warnings,
        }


# ------------------------------------------------------------------ helpers
def schema_version(manifest: dict[str, Any]) -> str | None:
    url = (manifest.get("metadata") or {}).get("dbt_schema_version")
    if not isinstance(url, str):
        return None
    m = re.search(r"/(v\d+)\.json", url)
    return m.group(1) if m else url


def _compiled(node: dict[str, Any]) -> str | None:
    for k in ("compiled_code", "compiled_sql"):
        v = node.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return None


def _clean_sql(sql: str) -> str:
    return sql.strip().rstrip(";").strip()


def _ident(label: str, v: Any) -> str:
    try:
        return validate_ident(str(v or "")).lower()
    except ValueError as e:
        raise PlanError(f"{label}: {e}") from e


class TargetMap:
    """dbt (database, schema) -> Trino (catalog, schema), with an override map.

    Override keys, most specific first: 'database.schema', 'schema', 'database'. Values: 'catalog.schema' (or just
    'catalog' for database keys / 'schema' for schema keys). `default_catalog` replaces a missing database.
    """

    def __init__(self, overrides: dict[str, str] | None, default_catalog: str | None):
        self.overrides = {str(k).lower(): str(v).lower() for k, v in (overrides or {}).items()}
        self.default_catalog = default_catalog.lower() if default_catalog else None

    def map(self, database: str | None, schema: str | None) -> tuple[str, str]:
        db = (database or self.default_catalog or "").lower()
        sc = (schema or "").lower()
        o = self.overrides
        if f"{db}.{sc}" in o:
            v = o[f"{db}.{sc}"]
            if "." not in v:
                raise PlanError(f"override for {db}.{sc} must be 'catalog.schema'")
            cat, sch = v.split(".", 1)
            return cat, sch
        cat, sch = db, sc
        if sc in o:
            sch = o[sc].split(".")[-1]
            if "." in o[sc]:
                cat = o[sc].split(".", 1)[0]
        if db in o and f"{db}.{sc}" not in o and sc not in o:
            cat = o[db].split(".")[0]
        if not cat:
            raise PlanError(f"no catalog for schema {sc!r}: set a default_catalog or an override")
        return cat, sch


def _job_name(project: str, kind: str, name: str) -> str:
    base = f"dbt.{project}.{kind + '.' if kind else ''}{name}"
    if len(base) <= JOB_NAME_MAX:
        return base
    return base[: JOB_NAME_MAX - 9] + "-" + hashlib.sha1(base.encode()).hexdigest()[:8]


def _rewrite(sql: str, node_map: dict[tuple[str, str, str], tuple[str, str, str]], tm: TargetMap, warn: list[str], who: str) -> str:
    """Map table references (3-part) through the target map so they point at the imported objects."""
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except Exception as e:
        warn.append(f"{who}: SQL does not parse as Trino SQL ({str(e).splitlines()[0][:120]}); references not rewritten")
        return sql
    changed = False
    for t in tree.find_all(exp.Table):
        if not t.catalog or not t.db or not t.name:
            continue
        key = (t.catalog.lower(), t.db.lower(), t.name.lower())
        new = node_map.get(key)
        if new is None:
            try:
                c, s = tm.map(key[0], key[1])
            except PlanError:
                continue
            new = (c, s, key[2])
        if new != key:
            t.set("catalog", exp.to_identifier(new[0]))
            t.set("db", exp.to_identifier(new[1]))
            t.set("this", exp.to_identifier(new[2]))
            changed = True
    return tree.sql(dialect="trino") if changed else sql


def _threshold(expr: Any) -> tuple[str, int]:
    """dbt error_if (default '!= 0') -> (sql operator, n): fail when failing_rows <op> n."""
    if expr in (None, ""):
        return "<>", 0
    m = _THRESHOLD_RE.match(str(expr))
    if not m:
        return "<>", 0
    op = {"!=": "<>", "==": "=", "<>": "<>"}.get(m.group(1), m.group(1))
    return op, int(m.group(2))


def check_sql(name: str, compiled: str, severity: str, error_if: Any) -> str:
    """SQL that returns the failing row count, and fails (Trino fail()) when it breaches error_if (severity error)."""
    inner = f"SELECT count(*) AS c FROM ({_clean_sql(compiled)}) AS dbt_failing"
    if severity == "warn":
        return f"SELECT c AS failing_rows FROM ({inner}) AS dbt_count"
    op, n = _threshold(error_if)
    msg = sql_literal(f"dbt test {name} failed: failing rows breach error_if ({op} {n})")
    return f"SELECT if(c {op} {n}, fail({msg}), c) AS failing_rows FROM ({inner}) AS dbt_count"


def _ancestors(start: str, parents: dict[str, set[str]]) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    while stack:
        for p in parents.get(stack.pop(), ()):
            if p not in seen:
                seen.add(p)
                stack.append(p)
    return seen


# ------------------------------------------------------------------ planner
def build_plan(manifest: Any, options: dict[str, Any] | None = None) -> Plan:  # noqa: C901
    opts = options or {}
    if not isinstance(manifest, dict) or not isinstance(manifest.get("nodes"), dict):
        raise PlanError("manifest must be a dbt manifest.json object with a 'nodes' map")
    warnings: list[str] = []
    meta = manifest.get("metadata") or {}
    project = str(opts.get("project") or meta.get("project_name") or "").strip()
    raw_nodes: dict[str, dict[str, Any]] = {
        uid: n for uid, n in manifest["nodes"].items()
        if isinstance(n, dict) and n.get("resource_type") in RESOURCE_TYPES
        and (n.get("config") or {}).get("enabled", True) is not False
    }
    if not raw_nodes:
        raise PlanError("manifest has no model, seed or test nodes")
    if not project:
        project = str(next(iter(raw_nodes.values())).get("package_name") or "dbt")
    project = re.sub(r"[^A-Za-z0-9_]", "_", project).lower()
    tm = TargetMap(opts.get("overrides"), opts.get("default_catalog"))
    include_tests = opts.get("include_tests", True)

    # keys: node name, falling back to unique_id when names collide (packages)
    names: dict[str, int] = {}
    for n in raw_nodes.values():
        names[n.get("name", "")] = names.get(n.get("name", ""), 0) + 1
    key_of = {uid: (n["name"] if names[n["name"]] == 1 else uid) for uid, n in raw_nodes.items()}
    if not include_tests:
        raw_nodes = {u: n for u, n in raw_nodes.items() if n["resource_type"] != "test"}

    # compiled SQL required for everything that runs
    missing = sorted(
        key_of[u] for u, n in raw_nodes.items()
        if n["resource_type"] != "seed" and _compiled(n) is None
    )
    if missing:
        shown = ", ".join(missing[:10]) + (f" and {len(missing) - 10} more" if len(missing) > 10 else "")
        raise PlanError(f"manifest is not compiled (no compiled_code for: {shown}); run `dbt compile` and upload target/manifest.json")
    for u, n in raw_nodes.items():
        if n.get("language", "sql") != "sql":
            raise PlanError(f"{key_of[u]}: only SQL models can be imported (language={n.get('language')!r})")

    # targets of models and seeds
    relation: dict[tuple[str, str, str], tuple[str, str, str]] = {}
    targets: dict[str, tuple[str, str, str]] = {}
    for u, n in raw_nodes.items():
        if n["resource_type"] == "test":
            continue
        cat, sch = tm.map(n.get("database"), n.get("schema"))
        who = key_of[u]
        tgt = (_ident(f"{who} catalog", cat), _ident(f"{who} schema", sch), _ident(f"{who} name", n.get("alias") or n.get("name")))
        targets[u] = tgt
        orig = (str(n.get("database") or "").lower(), str(n.get("schema") or "").lower(), str(n.get("alias") or n["name"]).lower())
        relation[orig] = tgt

    # raw edges: exactly depends_on.nodes restricted to imported node types
    edges: list[dict[str, str]] = []
    parents: dict[str, list[str]] = {}
    for u, n in raw_nodes.items():
        ps = []
        for d in (n.get("depends_on") or {}).get("nodes") or []:
            if d in raw_nodes and d != u:
                ps.append(d)
                edges.append({"from": key_of[d], "to": key_of[u]})
        parents[u] = ps

    nodes: list[dict[str, Any]] = []
    mvs: list[dict[str, Any]] = []
    jobs: list[dict[str, Any]] = []
    kind_of: dict[str, str] = {}  # uid -> action
    job_of: dict[str, str] = {}  # uid -> job name that the DAG node runs
    sev: dict[str, str] = {}
    owner, team = opts.get("owner"), opts.get("team")

    for u, n in sorted(raw_nodes.items(), key=lambda kv: key_of[kv[0]]):
        key, rt = key_of[u], n["resource_type"]
        cfg = n.get("config") or {}
        entry: dict[str, Any] = {
            "key": key, "unique_id": u, "name": n["name"], "resource_type": rt,
            "materialization": None, "action": None, "fqn": None, "job_name": None, "severity": None,
            "depends_on": [key_of[p] for p in parents[u]], "sources": [
                d for d in (n.get("depends_on") or {}).get("nodes") or [] if d.startswith("source.")],
            "sql": None, "flags": [], "description": n.get("description") or None,
        }
        if rt == "seed":
            c, s, t = targets[u]
            entry.update(materialization="seed", action="seed", fqn=make_fqn(c, s, t))
            entry["flags"].append("load the seed data separately (dbt seed); not part of the DAG")
        elif rt == "model":
            mat = str(cfg.get("materialized") or "view").lower()
            if mat not in MATERIALIZATIONS:
                raise PlanError(f"{key}: unsupported materialization {mat!r} (supported: {', '.join(sorted(MATERIALIZATIONS))})")
            kind = MATERIALIZATIONS[mat]
            c, s, t = targets[u]
            sql = _rewrite(_clean_sql(_compiled(n) or ""), relation, tm, warnings, key)
            entry.update(materialization=mat, fqn=make_fqn(c, s, t), sql=sql)
            if kind == "ephemeral":
                entry["action"] = "inline"
                entry["flags"].append("ephemeral: inlined as a CTE into its dependents")
            elif kind == "view":
                entry["action"] = "job"
                jn = _job_name(project, "", t)
                entry["job_name"] = jn
                job_of[u] = jn
                jobs.append({
                    "name": jn, "description": n.get("description") or f"dbt view {key}", "owner": owner, "team": team,
                    "catalog": c, "schema_name": s, "retries": 1, "labels": {"import": "dbt", "dbt_unique_id": u},
                    "statements": [{"kind": "sql", "sql": f'CREATE OR REPLACE VIEW "{c}"."{s}"."{t}" AS {sql}'}],
                })
            else:
                entry["action"] = "mv"
                mode, ikey = "replace", None
                if kind == "incremental":
                    uk = cfg.get("unique_key")
                    if isinstance(uk, list):
                        if len(uk) > 1:
                            entry["flags"].append(f"composite unique_key {uk}: only {uk[0]!r} is used")
                        uk = uk[0] if uk else None
                    if uk:
                        try:
                            ikey = validate_ident(str(uk))
                            mode = "append_incremental"
                            entry["flags"].append("incremental: best effort (append rows with key greater than the live maximum; no merge or delete)")
                        except ValueError:
                            entry["flags"].append(f"unique_key {uk!r} is not a plain column; falling back to full replace")
                    else:
                        entry["flags"].append("incremental without unique_key: falling back to full replace (best effort)")
                    entry["best_effort"] = True
                if mat == "materialized_view":
                    entry["flags"].append("materialized_view imported as a managed MV (replace)")
                try:
                    tree = sqlglot.parse(sql, read="trino")
                    ok = len([x for x in tree if x is not None]) == 1 and isinstance(tree[0], exp.Query)
                except Exception:
                    ok = False
                if not ok:
                    raise PlanError(f"{key}: compiled code is not a single SELECT that Trino SQL can parse")
                jn = f"mv.{make_fqn(c, s, t)}"
                entry["job_name"] = jn
                job_of[u] = jn
                mvs.append({
                    "catalog": c, "schema_name": s, "name": t, "definition_sql": sql, "refresh_mode": mode,
                    "incremental_key": ikey, "owner": owner, "team": team,
                    "description": n.get("description") or f"dbt model {key}",
                })
            for p in parents[u]:
                pn = raw_nodes[p]
                if pn["resource_type"] == "model" and str((pn.get("config") or {}).get("materialized")) == "ephemeral":
                    if f"__dbt__cte__{pn['name']}" not in (_compiled(n) or ""):
                        warnings.append(f"{key}: ephemeral parent {pn['name']} is not inlined in its compiled code; rerun dbt compile")
        else:  # test
            severity = str(cfg.get("severity") or "error").lower()
            severity = "warn" if severity == "warn" else "error"
            sev[u] = severity
            sql = _rewrite(_clean_sql(_compiled(n) or ""), relation, tm, warnings, key)
            stmt = check_sql(n["name"], sql, severity, cfg.get("error_if"))
            jn = _job_name(project, "test", n["name"])
            entry.update(materialization="test", action="check", job_name=jn, severity=severity, sql=sql)
            if severity == "warn":
                entry["flags"].append("severity warn: never fails the run or blocks downstream")
            job_of[u] = jn
            kind_of[u] = "check"
            jobs.append({
                "name": jn, "description": n.get("description") or f"dbt test {key}: fails when failing rows breach error_if",
                "owner": owner, "team": team, "retries": 0, "labels": {"import": "dbt", "dbt_unique_id": u, "dbt_test": "true"},
                "statements": [{"kind": "sql", "sql": stmt}],
            })
        kind_of.setdefault(u, entry["action"])
        nodes.append(entry)

    # ---- DAG: executable nodes only; ephemeral/seed parents collapse to their executable ancestors
    execable = {u for u in raw_nodes if kind_of.get(u) in ("mv", "job", "check")}

    def exec_parents(u: str, seen: set[str] | None = None) -> set[str]:
        seen = seen if seen is not None else set()
        out: set[str] = set()
        for p in parents[u]:
            if p in seen:
                continue
            seen.add(p)
            if p in execable:
                out.add(p)
            elif kind_of.get(p) == "inline":
                out |= exec_parents(p, seen)
        return out

    dparents: dict[str, set[str]] = {u: exec_parents(u) for u in execable}
    dedges: list[tuple[str, str]] = sorted(
        (key_of[p], key_of[u]) for u in execable for p in dparents[u])

    # severity-error tests block the children of the models they test
    children: dict[str, set[str]] = {}
    for u, ps in dparents.items():
        for p in ps:
            children.setdefault(p, set()).add(u)
    for t in sorted(u for u in execable if kind_of[u] == "check" and sev[u] == "error"):
        for m in sorted(p for p in dparents[t] if kind_of.get(p) != "check"):
            for c in sorted(children.get(m, ())):
                if kind_of[c] == "check" or c == t or c in dparents[t]:
                    continue
                if c in _ancestors(t, dparents):
                    continue
                if t in _ancestors(c, dparents):
                    continue
                dparents[c].add(t)
                children.setdefault(t, set()).add(c)
                dedges.append((key_of[t], key_of[c]))
    dag_nodes = [
        {"key": key_of[u], "job_name": job_of[u], "action": kind_of[u]}
        for u in sorted(execable, key=lambda x: key_of[x])
    ]
    dag_edges = [{"from": a, "to": b} for a, b in sorted(set(dedges))]
    dag_name = str(opts.get("dag_name") or f"dbt_{project}")
    return Plan(project, schema_version(manifest), dag_name, nodes, sorted(edges, key=lambda e: (e["from"], e["to"])),
                dag_nodes, dag_edges, mvs, jobs, warnings)
