#!/usr/bin/env python3
"""Remove acceptance-test and other test artifacts from the demo without touching the tests themselves.

What counts as test data (everything else is kept: the Acme Retail scenario, the shared catalog seed, the demo
seeds demo_* / kpi / marts / stg / tpch_raw, and the platform users and teams). The prefixes are the ones the
acceptance tests use (api/tests_acceptance): accept_, acc_ / acc5_ style (acc<digits>_), pm_, test_, scratch_ (a
hyphen works as well as the underscore). The same list drives the platform_metrics recompute purge
(api/console_api/features/platform_metrics/testdata.py; a unit test keeps the two equal).

  * users named with a test prefix, and query events whose client source names an acceptance run
    (accept-s3-bi, console-acceptance, ...) or that read/write only test schemas
  * Iceberg schemas with a test prefix (and team_accept_* self-service schemas)
  * console objects whose name / fqn has a segment starting with a test prefix, or whose team is a test team
    (test prefix or acceptance*)

Phases (apply order): resolve incidents (API), mark query_events internal (Postgres), delete the derived rows of those
queries (cost, chargeback assignment, usage, anomalies, workload class), delete console objects, drop the schemas
through Trino (CASCADE, falling back to per-object drops), then rebuild the platform_metrics rollups from scratch
(POST /api/v1/platform_metrics/recompute) so the dashboard no longer counts what was removed.
Every step is idempotent: a second --apply finds nothing.

Usage:
    python scripts/seed/cleanup_test_data.py              # --dry-run (default): print counts per kind
    python scripts/seed/cleanup_test_data.py --apply
    options: --api URL  --database-url DSN  --trino-url URL  --skip-trino  --skip-recompute
"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# --------------------------------------------------------------------------------------------- name rules
# POSIX regexes: identical meaning in Postgres (~*) and Python (re.IGNORECASE).
PREFIXES = ("accept", r"acc\d*", "pm", "test", "scratch")  # keep equal to platform_metrics/testdata.py
_P = "(" + "|".join(PREFIXES) + ")"
USER_RE = rf"^{_P}[_-]"
NAME_RE = rf"^(team_)?{_P}[_-]"  # a schema / catalog / object name
SEG_RE = rf"(^|\.)(team_)?{_P}[_-]"  # any dot-segment of an fqn or job name
TEAM_RE = rf"^({_P}[_-]|acceptance|test$)"
SRC_RE = r"(^|[-_])accept(ance)?([-_]|$)"  # client source of acceptance traffic
TBL_RE = rf"^[^.]+\.(team_)?{_P}[_-]"  # catalog.schema.table where the schema is a test schema
TITLE_RE = rf"(^|[ .])(team_)?{_P}[_-]"
MAPPING_RE = rf"^\^?{_P}([_-]|$)"

PARAMS: dict[str, str] = {
    "usr": USER_RE, "name": NAME_RE, "seg": SEG_RE, "team": TEAM_RE, "src": SRC_RE, "tbl": TBL_RE,
    "title": TITLE_RE, "mapping": MAPPING_RE,
}
# never dropped, whatever the patterns say
PROTECTED_SCHEMAS = frozenset({
    "acme", "acme_src", "kpi", "marts", "stg", "tpch_raw", "tpcds_raw", "information_schema", "system",
    "console", "console_meta",
})
PROTECTED_PREFIXES = ("demo",)

# A table (read: tables, or input_tables, which the rollups fall back to) counts when its schema (tbl) or its
# catalog (name, matched at the start of the fqn) has a test prefix.
# A write into a test schema counts too: CTAS and INSERT ... VALUES events carry only output_table, no tables.
Q_TEST = (
    "(user_name ~* %(usr)s OR source ~* %(src)s OR output_table ~* %(tbl)s OR output_table ~* %(name)s "
    "OR EXISTS (SELECT 1 FROM unnest(tables || input_tables) t WHERE t ~* %(tbl)s OR t ~* %(name)s))"
)
TEST_QUERY_IDS = f"(SELECT query_id FROM query_events WHERE {Q_TEST})"
JOB_WHERE = "(name ~* %(seg)s OR team ~* %(team)s OR owner ~* %(usr)s)"
DAG_WHERE = JOB_WHERE
TEST_JOB_IDS = f"(SELECT id::text FROM jobs_jobs WHERE {JOB_WHERE})"
TEST_DAG_IDS = f"(SELECT id::text FROM dags_dags WHERE {DAG_WHERE})"
TEST_TEAM_IDS = "(SELECT id FROM teams_teams WHERE name ~* %(team)s)"
INCIDENT_WHERE = (
    "status <> 'resolved' AND (fqn ~* %(seg)s OR title ~* %(title)s OR detail->>'user' ~* %(usr)s "
    f"OR detail->>'query_id' IN {TEST_QUERY_IDS} OR detail->>'target_id' IN {TEST_JOB_IDS} "
    f"OR detail->>'target_id' IN {TEST_DAG_IDS})"
)


def is_test_name(name: str | None) -> bool:
    """Schema / catalog / object name rule (also used for the Trino schema list)."""
    import re

    return bool(name) and re.search(NAME_RE, name or "", re.IGNORECASE) is not None


def is_protected_schema(name: str) -> bool:
    n = name.lower()
    return n in PROTECTED_SCHEMAS or n.startswith(PROTECTED_PREFIXES)


def test_schemas(existing: list[str]) -> list[str]:
    return sorted(s for s in existing if is_test_name(s) and not is_protected_schema(s))


# --------------------------------------------------------------------------------------------- plan


@dataclass(frozen=True)
class DeleteOp:
    kind: str
    table: str
    where: str
    note: str = ""


# Order matters: children and referencing rows before the things they point at.
DELETE_OPS: tuple[DeleteOp, ...] = (
    # derived rows of test queries (cost, chargeback assignment, workload class, usage, anomalies, reads)
    DeleteOp("cost rows (cost_model_query)", "cost_model_query", f"query_id IN {TEST_QUERY_IDS}"),
    DeleteOp("chargeback assignments", "chargeback_query_team", f"query_id IN {TEST_QUERY_IDS}"),
    DeleteOp("workload classes", "workload_classifier_query_class", f"query_id IN {TEST_QUERY_IDS}"),
    DeleteOp("anomalies", "anomalies_anomalies", "user_name ~* %(usr)s"),
    DeleteOp("usage rows (table)", "usage_table_daily", "user_name ~* %(usr)s OR fqn ~* %(seg)s"),
    DeleteOp("usage rows (column)", "usage_column_daily", "user_name ~* %(usr)s OR fqn ~* %(seg)s"),
    DeleteOp("sensitive-read rows", "gov_sensitive_reads_reads", "user_name ~* %(usr)s OR fqn ~* %(seg)s"),
    # console objects, dependents first
    DeleteOp("schedules", "schedules_schedules",
             f"name ~* %(seg)s OR target_name ~* %(seg)s OR owner ~* %(usr)s OR target_id IN {TEST_JOB_IDS} "
             f"OR target_id IN {TEST_DAG_IDS}"),
    DeleteOp("event triggers", "event_triggers_triggers",
             f"watch_fqn ~* %(seg)s OR owner ~* %(usr)s OR target_id IN {TEST_JOB_IDS} OR target_id IN {TEST_DAG_IDS}"),
    DeleteOp("subscriptions", "subscriptions_subs", "subject_fqn ~* %(seg)s OR subscriber ~* %(usr)s"),
    DeleteOp("freshness SLAs", "freshness_sla_slas", "fqn ~* %(seg)s OR owner ~* %(usr)s"),
    DeleteOp("quality checks", "quality_checks_checks",
             "fqn ~* %(seg)s OR name ~* %(seg)s OR owner ~* %(usr)s OR created_by ~* %(usr)s"),
    DeleteOp("impact consumers", "impact_analysis_consumers",
             "name ~* %(usr)s OR owner ~* %(usr)s OR match_user ~* %(usr)s"),
    DeleteOp("catalog rollouts", "catalog_rollout_runs", "catalog ~* %(name)s OR requested_by ~* %(usr)s"),
    DeleteOp("releases", "releases_releases",
             "name ~* %(usr)s OR catalog ~* %(name)s OR created_by ~* %(usr)s"),
    DeleteOp("iceberg maintenance policies", "iceberg_maintenance_policies", "table_fqn ~* %(seg)s"),
    DeleteOp("managed MVs", "managed_mv_defs",
             "schema_name ~* %(name)s OR name ~* %(name)s OR team ~* %(team)s OR owner ~* %(usr)s"),
    DeleteOp("worksheets", "query_editor_saved", "owner ~* %(usr)s"),
    DeleteOp("jobs", "jobs_jobs", JOB_WHERE),
    DeleteOp("DAGs", "dags_dags", DAG_WHERE),
    DeleteOp("grants", "workflow_rbac_grants", "team ~* %(team)s OR schema_name ~* %(name)s OR catalog ~* %(name)s"),
    DeleteOp("team mappings", "teams_mappings", f"team_id IN {TEST_TEAM_IDS} OR pattern ~* %(mapping)s"),
    DeleteOp("team members", "teams_members", f"team_id IN {TEST_TEAM_IDS} OR user_name ~* %(usr)s"),
    DeleteOp("teams", "teams_teams", "name ~* %(team)s"),
    DeleteOp("tags", "gov_tags_tags", "fqn ~* %(seg)s OR created_by ~* %(usr)s"),
    DeleteOp("tag history", "gov_tags_history", "fqn ~* %(seg)s OR actor ~* %(usr)s"),
    DeleteOp("contacts / owners", "gov_tags_contacts", "fqn ~* %(seg)s"),
    DeleteOp("freshness table state", "freshness_tables", "schema_name ~* %(name)s"),
    DeleteOp("health scores", "health_score_snapshots", "fqn ~* %(seg)s"),
    DeleteOp("inventory objects", "gov_inventory_objects", "fqn ~* %(seg)s"),
    DeleteOp("search index rows", "explorer_search_index", "fqn ~* %(seg)s"),
    DeleteOp("lineage edges", "lineage_edges", "src ~* %(seg)s OR dst ~* %(seg)s"),
    DeleteOp("lineage nodes", "lineage_nodes", "id ~* %(seg)s"),
    # acceptance requests carry X-Request-Id acc-<test>-..., so refusals they provoke as demo users (ana.lyst) go too
    DeleteOp("denied-request records", "core_access_events", "user_name ~* %(usr)s OR rid ~* %(usr)s"),
    DeleteOp("test login users", "auth_users", "user_name ~* %(usr)s"),
)


class Db(Protocol):
    def table_exists(self, table: str) -> bool: ...
    def count(self, sql: str, params: dict[str, Any]) -> int: ...
    def execute(self, sql: str, params: dict[str, Any]) -> int: ...
    def column(self, sql: str, params: dict[str, Any]) -> list[Any]: ...


class PgDb:
    def __init__(self, dsn: str) -> None:
        import psycopg

        self.conn = psycopg.connect(dsn, autocommit=True)

    def table_exists(self, table: str) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
            return bool(cur.fetchone()[0])

    def count(self, sql: str, params: dict[str, Any]) -> int:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()[0])

    def execute(self, sql: str, params: dict[str, Any]) -> int:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return max(cur.rowcount, 0)

    def column(self, sql: str, params: dict[str, Any]) -> list[Any]:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return [r[0] for r in cur.fetchall()]

    def close(self) -> None:
        self.conn.close()


@dataclass
class Report:
    rows: list[tuple[str, int, str]] = field(default_factory=list)  # kind, n, note

    def add(self, kind: str, n: int, note: str = "") -> None:
        self.rows.append((kind, n, note))

    @property
    def total(self) -> int:
        return sum(n for _, n, _ in self.rows)

    def render(self, title: str) -> str:
        width = max([len(k) for k, _, _ in self.rows] + [10])
        lines = [title, "-" * (width + 14)]
        lines += [f"{k:<{width}}  {n:>8}  {note}".rstrip() for k, n, note in self.rows]
        lines += ["-" * (width + 14), f"{'total':<{width}}  {self.total:>8}"]
        return "\n".join(lines)


def test_catalogs(db: Db) -> list[str]:
    """Dynamic catalogs created by tests (catalogs_admin), removed through the API."""
    if not db.table_exists("catalogs_admin_catalogs"):
        return []
    return [str(n) for n in db.column("SELECT name FROM catalogs_admin_catalogs WHERE name ~* %(name)s ORDER BY name", PARAMS)]


def count_plan(db: Db, schemas_by_name: dict[str, int]) -> Report:
    """Counts per kind of everything that would be removed (read-only)."""
    rep = Report()
    if db.table_exists("incidents_incidents"):
        rep.add("incidents to resolve", db.count(f"SELECT count(*) FROM incidents_incidents WHERE {INCIDENT_WHERE}", PARAMS))
    rep.add(
        "query events to mark internal",
        db.count(f"SELECT count(*) FROM query_events WHERE NOT internal AND {Q_TEST}", PARAMS),
    )
    for op in DELETE_OPS:
        if not db.table_exists(op.table):
            continue
        rep.add(op.kind, db.count(f"SELECT count(*) FROM {op.table} WHERE {op.where}", PARAMS), op.note)
    cats = test_catalogs(db)
    rep.add("dynamic catalogs to delete", len(cats), ", ".join(cats))
    rep.add("iceberg schemas to drop", len(schemas_by_name), ", ".join(sorted(schemas_by_name)[:6]) + (" ..." if len(schemas_by_name) > 6 else ""))
    rep.add("iceberg tables/views in them", sum(schemas_by_name.values()))
    return rep


def resolve_incidents(db: Db, api: Any | None) -> tuple[int, int]:
    """Resolve open test incidents through the API (SQL fallback). Returns (via_api, via_sql)."""
    if not db.table_exists("incidents_incidents"):
        return 0, 0
    ids = db.column(f"SELECT id FROM incidents_incidents WHERE {INCIDENT_WHERE} ORDER BY id", PARAMS)
    via_api = 0
    leftover: list[int] = []
    for i in ids:
        ok = False
        if api is not None:
            try:
                msg = urllib.parse.quote("test data cleanup")
                api.call("POST", f"/api/v1/incidents/{i}/resolve?resolution={msg}")
                ok = True
            except Exception:  # noqa: BLE001  - fall through to SQL
                ok = False
        if ok:
            via_api += 1
        else:
            leftover.append(i)
    via_sql = 0
    if leftover:
        via_sql = db.execute(
            "UPDATE incidents_incidents SET status = 'resolved', resolved_at = now(), "
            "resolution = 'test data cleanup' WHERE id = ANY(%(ids)s) AND status <> 'resolved'",
            {"ids": leftover},
        )
    return via_api, via_sql


def apply_db(db: Db, api: Any | None) -> Report:
    rep = Report()
    a, s = resolve_incidents(db, api)
    rep.add("incidents resolved", a + s, f"{a} via API, {s} via SQL")
    # mark events first; the derived-row deletes below key off the same predicate
    rep.add(
        "query events marked internal",
        db.execute(f"UPDATE query_events SET internal = true WHERE NOT internal AND {Q_TEST}", PARAMS),
    )
    for op in DELETE_OPS:
        if not db.table_exists(op.table):
            continue
        rep.add(op.kind + " removed", db.execute(f"DELETE FROM {op.table} WHERE {op.where}", PARAMS))
    removed = 0
    for name in test_catalogs(db):
        if api is None:
            continue
        try:
            api.call("DELETE", f"/api/v1/catalogs_admin/catalogs/{urllib.parse.quote(name)}?confirm={urllib.parse.quote(name)}")
            removed += 1
        except Exception as e:  # noqa: BLE001
            print(f"  warn: delete catalog {name}: {e}")
    rep.add("dynamic catalogs deleted", removed)
    return rep


# --------------------------------------------------------------------------------------------- trino


def list_test_schemas(trino: Any, catalog: str = "iceberg") -> dict[str, int]:
    """Test schema -> number of tables/views in it."""
    schemas = [r[0] for r in trino.rows(f"SELECT schema_name FROM {catalog}.information_schema.schemata")]
    out = {s: 0 for s in test_schemas(schemas)}
    if out:
        for schema, n in trino.rows(
            f"SELECT table_schema, count(*) FROM {catalog}.information_schema.tables GROUP BY 1"
        ):
            if schema in out:
                out[schema] = int(n)
    return out


def drop_schema(trino: Any, schema: str, catalog: str = "iceberg") -> str:
    """CASCADE first; if the connector refuses, drop views then tables one by one, then the schema."""
    from common import TrinoError

    try:
        trino.execute(f'DROP SCHEMA IF EXISTS {catalog}."{schema}" CASCADE')
        return "cascade"
    except TrinoError:
        pass
    objs = trino.rows(
        f"SELECT table_name, table_type FROM {catalog}.information_schema.tables WHERE table_schema = '{schema}'"
    )
    for name, kind in sorted(objs, key=lambda r: r[1] != "VIEW"):
        verb = "VIEW" if kind == "VIEW" else "TABLE"
        try:
            trino.execute(f'DROP {verb} IF EXISTS {catalog}."{schema}"."{name}"')
        except TrinoError as e:
            print(f"    warn: drop {verb.lower()} {schema}.{name}: {e}")
    trino.execute(f'DROP SCHEMA IF EXISTS {catalog}."{schema}"')
    return "per-object"


# --------------------------------------------------------------------------------------------- platform_metrics


def recompute_platform_metrics(api: Any) -> str:
    """Rebuild the platform_metrics rollups from scratch so they stop counting what was just removed."""
    try:
        out = api.call("POST", "/api/v1/platform_metrics/recompute", timeout=900)
    except Exception as e:  # noqa: BLE001  - an older API without the endpoint, or the feature not installed
        return f"skipped ({e})"
    return f"{out.get('events', 0)} events re-read, {out.get('api_denials', 0)} API denials, purged {out.get('purged_test_rows') or 'nothing'}"


# --------------------------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="print what would be done (default)")
    mode.add_argument("--apply", action="store_true", help="do it")
    p.add_argument("--api", default=os.environ.get("CONSOLE_API", "http://localhost:8700"))
    p.add_argument("--database-url", default=os.environ.get("CONSOLE_DATABASE_URL", "postgresql://console:console@localhost:5433/console"))
    p.add_argument("--trino-url", default=os.environ.get("CONSOLE_TRINO_URL", "http://localhost:8080"))
    p.add_argument("--skip-trino", action="store_true", help="leave the Iceberg schemas alone")
    p.add_argument("--skip-recompute", action="store_true", help="do not rebuild the platform_metrics rollups at the end")
    args = p.parse_args(argv)

    from common import Trino
    from demo_config import Api

    db = PgDb(args.database_url)
    api = Api(args.api, "admin")
    schemas: dict[str, int] = {}
    trino_ctx = None
    if not args.skip_trino:
        trino_ctx = Trino(args.trino_url)
        schemas = list_test_schemas(trino_ctx)

    print(count_plan(db, schemas).render("Test data found" + ("" if args.apply else " (dry run, nothing changed)")))
    if not args.apply:
        print("\nRe-run with --apply to remove it.")
        return 0

    print()
    print(apply_db(db, api).render("Removed from Postgres / API"))
    if trino_ctx is not None:
        print("\nDropping Iceberg schemas")
        failed = 0
        for schema in sorted(schemas):
            try:
                print(f"  {schema}: {drop_schema(trino_ctx, schema)}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"  {schema}: FAILED {e}")
        trino_ctx.close()
        if failed:
            db.close()
            return 1
    db.close()
    if not args.skip_recompute:
        print("\nRebuilding platform_metrics rollups")
        print(f"  {recompute_platform_metrics(api)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
