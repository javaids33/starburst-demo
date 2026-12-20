"""dataset_heat unit tests: rating, rollup, read model, cleanup safety, actions, HTTP (FakeDb, no database)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from console_api.features.dataset_heat import config as cfgmod
from console_api.features.dataset_heat import exclusion, inventory, rollup, service, worker
from console_api.features.dataset_heat.rating import effective_idle_days, rate
from console_api.testing import FakeDb, FakeTrino, app_client, make_ctx

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
CFG = cfgmod.merge({})


def ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


# ------------------------------------------------------------------------------------------ rating
@pytest.mark.parametrize(
    ("r7", "r30", "idle", "hist", "want"),
    [
        (25, 30, 0.1, 90, "hot"),
        (24, 30, 0.1, 90, "warm"),
        (0, 5, 20, 90, "warm"),
        (0, 4, 20, 90, "cool"),
        (0, 0, 30, 90, "cool"),
        (0, 0, 31, 90, "cold"),
        (0, 0, 90, 90, "cold"),
        (0, 0, 91, 120, "dormant"),
        (0, 0, None, 120, "dormant"),
    ],
)
def test_rate_thresholds(r7, r30, idle, hist, want):
    assert rate(r7, r30, idle, hist, CFG)[0] == want


def test_never_read_with_short_history_is_only_cold_and_flagged():
    assert rate(0, 0, None, 30, CFG) == ("cold", True)


def test_thresholds_are_configurable():
    cfg = cfgmod.merge({"hot_reads_7d": 2, "cool_days": 5, "cold_days": 10})
    assert rate(2, 2, 0, 90, cfg)[0] == "hot"
    assert rate(0, 0, 6, 90, cfg)[0] == "cold"
    assert rate(0, 0, 11, 90, cfg)[0] == "dormant"


def test_effective_idle_never_read_uses_history():
    assert effective_idle_days(None, 75) == 75 and effective_idle_days(12.5, 75) == 12.5


def test_config_validation():
    assert cfgmod.validate({"idle_days": "45", "keep_tags": [" Keep "]}) == {"idle_days": 45, "keep_tags": ["keep"]}
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.validate({"nope": 1})
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.validate({"idle_days": 0})
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.check_order(cfgmod.merge({"cool_days": 100, "cold_days": 50}))


# ------------------------------------------------------------------------------------------ rollup
def ev(seq: int, tables: list[str], *, user="ana", source="superset", out: str | None = None, state="FINISHED",
       days_ago: float = 1) -> dict[str, Any]:
    return {"completed_seq": seq, "input_tables": tables, "tables": tables, "user_name": user, "source": source,
            "output_table": out, "state": state, "end_time": ago(days_ago)}


def test_norm_fqn_folds_mv_physical_and_drops_system():
    mvs = {"iceberg.s.m"}
    assert rollup.norm_fqn("Iceberg.S.M__v3", mvs) == "iceberg.s.m"
    assert rollup.norm_fqn("iceberg.s.t__v3", mvs) == "iceberg.s.t__v3"
    assert rollup.norm_fqn("iceberg.s.t$snapshots") == "iceberg.s.t"
    assert rollup.norm_fqn("system.runtime.queries") is None
    assert rollup.norm_fqn("iceberg.information_schema.tables") is None
    assert rollup.norm_fqn("a.b") is None


def test_tool_of_normalises_source():
    assert rollup.tool_of({"source": "Superset/2.1"}) == "superset"
    assert rollup.tool_of({"source": "console-managed_mv"}) == "console"
    assert rollup.tool_of({"source": None, "user_agent": "trino-cli/484"}) == "trino-cli"
    assert rollup.tool_of({}) == "unknown"


def test_aggregate_counts_reads_writes_users_tools():
    cells = rollup.aggregate([
        ev(1, ["iceberg.s.a", "iceberg.s.b"]),
        ev(2, ["iceberg.s.a"], user="bo", source="tableau"),
        ev(3, ["iceberg.s.a"], out="iceberg.s.c", source="dbt"),
        ev(4, ["iceberg.s.a"], out="iceberg.s.d", state="FAILED", source="dbt"),
    ])
    by = {(c["fqn"], c["user"], c["tool"]): c for c in cells}
    assert by[("iceberg.s.a", "ana", "superset")]["reads"] == 1
    assert by[("iceberg.s.a", "bo", "tableau")]["reads"] == 1
    assert by[("iceberg.s.c", "ana", "dbt")]["writes"] == 1
    assert ("iceberg.s.d", "ana", "dbt") not in by  # failed write is not a write
    assert by[("iceberg.s.a", "ana", "dbt")]["reads"] == 2 and by[("iceberg.s.a", "ana", "dbt")]["min_seq"] == 3


def test_a_view_read_counts_although_input_tables_only_lists_its_base_table():
    e = {**ev(1, ["iceberg.s.base"]), "tables": ["iceberg.s.v", "iceberg.s.base"]}
    by = {c["fqn"]: c for c in rollup.aggregate([e])}
    assert by["iceberg.s.v"]["reads"] == 1 and by["iceberg.s.base"]["reads"] == 1


async def test_store_guards_replays_with_min_seq():
    db = FakeDb()
    cells = rollup.aggregate([ev(5, ["iceberg.s.a"])])
    await rollup.store(db, cells)
    sql, args = db.executed[0]
    assert "WHERE dataset_heat_daily.last_seq < %s" in sql
    assert args[-1] == 5 and args[-2] == 5  # last_seq = max_seq, guard = min_seq


async def test_consume_advances_watermark_and_stores():
    db = FakeDb()
    db.when("FROM core_watermarks", [{"value": 0}])
    db.when("FROM query_events_completed", [ev(1, ["iceberg.s.a"]), ev(2, ["iceberg.s.a"])])
    ctx = make_ctx(db=db)
    assert await worker.consume(ctx) == 2
    assert db.calls("INSERT INTO dataset_heat_daily")
    assert db.calls("INSERT INTO core_watermarks")


# ------------------------------------------------------------------------------------------ inventory
async def test_inventory_lists_catalogs_skips_excluded_and_mv_physical():
    t = FakeTrino()
    t.when(r"system\.metadata\.catalogs", ["c", "k"], [["iceberg", "iceberg"], ["system", "system"]])
    t.when(r'"iceberg"\.information_schema\.tables', ["s", "n", "t"],
           [["s", "a", "BASE TABLE"], ["s", "v", "VIEW"], ["s", "m", "VIEW"], ["s", "m__v2", "BASE TABLE"]])
    db = FakeDb()
    res = await inventory.refresh(make_ctx(db=db, trino=t), CFG, {"iceberg.s.m"})
    assert res["objects"] == 3
    rows = [c[1] for c in db.executed if "INSERT INTO dataset_heat_objects" in c[0]]
    assert {r[0] for r in rows} == {"iceberg.s.a", "iceberg.s.v", "iceberg.s.m"}
    assert all(c["source"] == "console-internal" for c in t.calls)
    assert db.calls("SET present = false")
    gone = [c for c in db.executed if "NOT (catalog = ANY" in c[0]]
    assert gone and gone[0][1][0] == ["iceberg"]  # objects of dropped or excluded catalogs leave the inventory


# ------------------------------------------------------------------------------------------ read model
def obj(f: str, kind: str = "table", connector: str = "iceberg") -> dict[str, Any]:
    c, s, n = f.split(".")
    return {"fqn": f, "catalog": c, "schema_name": s, "name": n, "kind": kind, "connector": connector,
            "present": True, "first_seen": ago(100)}


def agg(f: str, r7=0, r30=0, r90=0, last_read: float | None = None, users=1, tools=("superset",), writer=(),
        last_write: float | None = None) -> dict[str, Any]:
    return {"fqn": f, "reads_7d": r7, "reads_30d": r30, "reads_90d": r90, "reads_all": r90, "writes_30d": 0,
            "users_30d": users, "users_90d": users, "tools_30d": len(tools), "tools_90d": len(tools),
            "tools": list(tools), "tools_recent": list(tools) if r30 else [], "writer_tools": list(writer),
            "last_read_at": ago(last_read) if last_read is not None else None,
            "last_write_at": ago(last_write) if last_write is not None else None}


def make_db(objs, aggs, *, edges=(), contacts=(), tags=(), storage=(), mvs=(), history_days=90) -> FakeDb:
    db = FakeDb()
    db.when("FROM dataset_heat_daily GROUP BY fqn", aggs)
    db.when("FROM dataset_heat_objects", objs)
    db.when(r"SELECT min\(day\)", [{"min": (NOW - timedelta(days=history_days - 1)).date()}])
    db.when("FROM lineage_edges", [{"src": s, "dst": d} for s, d in edges])
    db.when("FROM gov_tags_contacts", list(contacts))
    db.when("FROM gov_tags_tags", list(tags))
    db.when("FROM storage_growth_latest", [
        {"catalog": f.split(".")[0], "schema_name": f.split(".")[1], "table_name": f.split(".")[2],
         "total_bytes": b, "record_count": 10, "file_count": 1} for f, b in storage])
    db.when("FROM managed_mv_defs", list(mvs))
    return db


def estate() -> FakeDb:
    objs = [obj("iceberg.mart.hot"), obj("iceberg.mart.warm"), obj("iceberg.mart.old"), obj("iceberg.raw.dead"),
            obj("iceberg.stg.view_dead", "view"), obj("iceberg.raw.feeds"), obj("iceberg.mart.child"),
            obj("iceberg.mart.mv")]
    aggs = [agg("iceberg.mart.hot", 40, 100, 300, 0.1, users=5, tools=("tableau", "superset")),
            agg("iceberg.mart.warm", 1, 6, 9, 2),
            agg("iceberg.mart.old", 0, 0, 3, 70),
            agg("iceberg.raw.feeds", 0, 0, 1, 80, writer=("dbt",), last_write=0.5),
            agg("iceberg.mart.child", 0, 0, 1, 85),
            agg("iceberg.mart.mv", 0, 2, 2, 20, tools=("dbt",)),
            agg("iceberg.gone.table", 1, 1, 1, 1),
            agg("src_pg.public.orders", 2, 2, 2, 1)]
    return make_db(
        objs, aggs, edges=[("iceberg.raw.feeds", "iceberg.mart.child"), ("iceberg.raw.dead", "iceberg.stg.view_dead")],
        contacts=[{"fqn": "iceberg.mart", "owner": "mia", "team": "marketing"}],
        tags=[{"fqn": "iceberg.mart.old", "key": "tier", "value": "critical"},
              {"fqn": "iceberg.mart", "key": "certified", "value": "true"}],
        storage=[("iceberg.mart.old", 5 * 1024**3), ("iceberg.raw.dead", 2 * 1024**3), ("iceberg.raw.feeds", 10**9),
                 ("iceberg.mart.child", 10**8)],
    )


async def test_build_rows_ratings_owner_and_dropped_objects():
    ctx = make_ctx(db=estate())
    rows, meta = await service.build_rows(ctx, CFG, NOW)
    by = {r["fqn"]: r for r in rows}
    assert by["iceberg.mart.hot"]["rating"] == "hot" and by["iceberg.mart.warm"]["rating"] == "warm"
    assert by["iceberg.mart.old"]["rating"] == "cold"
    assert by["iceberg.raw.dead"]["rating"] == "dormant"  # never read and the history already covers cold_days
    assert by["iceberg.raw.dead"]["never_read"] and by["iceberg.raw.dead"]["history_limited"] is False
    assert "iceberg.gone.table" not in by  # inventoried catalog, object absent: dropped
    assert by["src_pg.public.orders"]["origin"] == "federated"
    assert by["iceberg.raw.feeds"]["origin"] == "dbt"
    assert by["iceberg.mart.hot"]["owner"] == "mia" and by["iceberg.mart.hot"]["certified"]
    assert by["iceberg.mart.old"]["keep"] and by["iceberg.mart.old"]["tier"] == "critical"
    assert by["iceberg.stg.view_dead"]["storage_bytes"] == 0 and by["iceberg.raw.dead"]["storage_bytes"] == 2 * 1024**3
    assert by["iceberg.mart.mv"]["pipeline_only"]
    assert meta["history_days"] == 90 and meta["sources"]["lineage"]


async def test_optional_sources_missing_degrades():
    db = estate()
    db.when("FROM lineage_edges", error=RuntimeError('relation "lineage_edges" does not exist'))
    rows, meta = await service.build_rows(make_ctx(db=db), CFG, NOW)
    assert meta["sources"]["lineage"] is False and rows


async def test_overview_counts_and_storage_by_rating():
    rows, meta = await service.build_rows(make_ctx(db=estate()), CFG, NOW)
    ov = service.overview(rows, meta)
    assert sum(ov["counts"].values()) == len(rows) == ov["total"]
    assert ov["counts"]["hot"] == 1
    assert ov["bytes"]["cold"] >= 6 * 1024**3 and ov["bytes"]["dormant"] == 2 * 1024**3
    mart = next(s for s in ov["by_schema"] if s["schema"] == "mart")
    assert mart["cells"][0]["rating"] == "hot" and len(mart["cells"]) == mart["total"]
    assert ov["top_hot"][0]["fqn"] == "iceberg.mart.hot"


async def test_filter_and_sort():
    rows, meta = await service.build_rows(make_ctx(db=estate()), CFG, NOW)
    assert {r["fqn"] for r in service.filter_rows(rows, meta, rating="hot,warm")} == {
        "iceberg.mart.hot", "iceberg.mart.warm"}
    idle = service.filter_rows(rows, meta, min_idle_days=60)
    assert {r["fqn"] for r in idle} >= {"iceberg.mart.old", "iceberg.raw.dead"}
    assert "iceberg.mart.warm" not in {r["fqn"] for r in idle}
    mine = service.filter_rows(rows, meta, owner="marketing", schema="mart")
    assert mine and all(r["schema"] == "mart" for r in mine)
    top = service.sort_rows(rows, "reads_30d", "desc")
    assert top[0]["fqn"] == "iceberg.mart.hot"


# ------------------------------------------------------------------------------------------ cleanup
class FakeConsumers:
    async def match_consumers(self, user, source, tags=None):
        return [{"name": "exec-dashboard"}] if source == "tableau" else []


async def cleanup(ctx=None, **kw):
    ctx = ctx or make_ctx(db=estate())
    rows, meta = await service.build_rows(ctx, CFG, NOW)
    return await service.candidates(ctx, rows, meta, CFG, **kw), rows, meta


async def test_candidates_blockers_and_safe_first_ordering():
    res, _, _ = await cleanup(idle_days=60)
    by = {i["fqn"]: i for i in res["items"]}
    assert "iceberg.mart.warm" not in by and "iceberg.mart.hot" not in by
    assert by["iceberg.mart.old"]["safe"] is False
    assert [b["kind"] for b in by["iceberg.mart.old"]["blockers"]] == ["keep_tag", "certified"] or \
        {b["kind"] for b in by["iceberg.mart.old"]["blockers"]} >= {"keep_tag"}
    feeds = {b["kind"] for b in by["iceberg.raw.feeds"]["blockers"]}
    assert "written_recently" in feeds
    # a table whose only dependent is itself idle is deletable, with a soft warning
    dead = by["iceberg.raw.dead"]
    assert dead["safe"] and any(b["kind"] == "dependents_idle" for b in dead["blockers"])
    assert by["iceberg.stg.view_dead"]["safe"] and not by["iceberg.stg.view_dead"]["blockers"]
    order = [i["fqn"] for i in res["items"]]
    assert order.index("iceberg.stg.view_dead") < order.index("iceberg.raw.dead") < order.index("iceberg.mart.old")
    s = res["summary"]
    assert s["safe"] == 3 and s["reclaim_bytes"] == 2 * 1024**3 + 10**8
    assert s["reclaim_usd_month"] == pytest.approx((2 + 10**8 / 1024**3) * 0.023, abs=1e-3)
    assert s["history_warning"] is None


async def test_live_dependent_blocks_and_x_is_configurable():
    res, _, _ = await cleanup(idle_days=60)
    child = next(i for i in res["items"] if i["fqn"] == "iceberg.mart.child")
    assert child["safe"]
    res2, _, _ = await cleanup(idle_days=100)
    assert "iceberg.mart.child" not in {i["fqn"] for i in res2["items"]}
    res3, _, _ = await cleanup(idle_days=60, safe_only=True, sort="bytes")
    assert all(i["safe"] for i in res3["items"])
    # raw.feeds feeds child, which is idle >= 60 -> soft; but it was written 0.5d ago -> hard
    feeds = next(i for i in (await cleanup(idle_days=60))[0]["items"] if i["fqn"] == "iceberg.raw.feeds")
    assert {b["kind"]: b["severity"] for b in feeds["blockers"]}["written_recently"] == "hard"


async def test_registered_consumer_blocks_and_history_warning():
    db = estate()
    db.when("FROM dataset_heat_daily WHERE fqn = ANY", [
        {"fqn": "iceberg.mart.old", "user_name": "vic", "tool": "tableau"},
        {"fqn": "iceberg.raw.dead", "user_name": "xan", "tool": "trino-cli"}])
    ctx = make_ctx(db=db)
    ctx.registry.register("service", "impact_analysis", FakeConsumers())
    res, _, _ = await cleanup(ctx, idle_days=60)
    old = next(i for i in res["items"] if i["fqn"] == "iceberg.mart.old")
    assert any(b["kind"] == "registered_consumer" for b in old["blockers"])
    short = make_db([obj("iceberg.a.t")], [], history_days=20)
    ctx2 = make_ctx(db=short)
    rows, meta = await service.build_rows(ctx2, CFG, NOW)
    res = await service.candidates(ctx2, rows, meta, CFG, idle_days=60)
    assert res["total"] == 0 and res["summary"]["history_warning"]
    assert rows[0]["rating"] == "cold" and rows[0]["history_limited"]


# ------------------------------------------------------------------------------------------ actions
class FakeGov:
    def __init__(self):
        self.tags: list[tuple[str, str, str]] = []
        self.deleted: list[tuple[str, str]] = []

    async def set_tag(self, fqn, key, value, source="manual", actor=None, confidence=None):
        self.tags.append((fqn, key, value))
        return True

    async def delete_tag(self, fqn, key, actor=None):
        self.deleted.append((fqn, key))
        return True


class FakeNotify:
    def __init__(self):
        self.sent: list[dict[str, Any]] = []

    async def send(self, **kw):
        self.sent.append(kw)
        return [1]


class FakeReleases:
    def __init__(self):
        self.created: list[dict[str, Any]] = []

    async def create_planned(self, **kw):
        self.created.append(kw)
        return {"id": 77}


def act_ctx(*, releases=False):
    ctx = make_ctx(db=estate())
    gov, notify = FakeGov(), FakeNotify()
    ctx.registry.register("service", "gov_tags", gov)
    ctx.registry.register("service", "notify", notify)
    rel = FakeReleases()
    if releases:
        ctx.registry.register("service", "releases", rel)
    return ctx, gov, notify, rel


async def do(ctx, action, fqns, **kw):
    rows, meta = await service.build_rows(ctx, CFG, NOW)
    return await service.act(ctx, action, fqns, "sre", rows=rows, meta=meta, cfg=CFG, **kw)


async def test_deprecate_writes_gov_tags_and_audit():
    ctx, gov, _, _ = act_ctx()
    res = await do(ctx, "deprecate", ["iceberg.raw.dead", "iceberg.nope.x"])
    assert [r["ok"] for r in res["results"]] == [True, False]
    assert ("iceberg.raw.dead", "lifecycle", "deprecated") in gov.tags
    assert any(k == "deprecated_on" for _, k, _ in gov.tags)
    assert ctx.db.calls("INSERT INTO dataset_heat_actions")


async def test_notify_owner_goes_through_notify_with_fqn():
    ctx, _, notify, _ = act_ctx()
    res = await do(ctx, "notify", ["iceberg.mart.old"])
    assert res["results"][0]["owner"] == "mia" and res["results"][0]["queued"] == 1
    assert notify.sent[0]["fqn"] == "iceberg.mart.old" and notify.sent[0]["kind"] == "dataset_heat.cleanup"


async def test_schedule_drop_creates_planned_release_when_installed():
    ctx, gov, _, rel = act_ctx(releases=True)
    day = (NOW + timedelta(days=14)).date()
    res = await do(ctx, "schedule_drop", ["iceberg.raw.dead", "iceberg.stg.view_dead", "iceberg.mart.old"],
                   planned_for=day)
    assert res["mode"] == "release" and res["release"] == {"id": 77}
    ok = {r["fqn"] for r in res["results"] if r["ok"]}
    assert ok == {"iceberg.raw.dead", "iceberg.stg.view_dead"}
    blocked = next(r for r in res["results"] if not r["ok"])
    assert blocked["fqn"] == "iceberg.mart.old" and "keep" in blocked["error"]
    items = rel.created[0]["items"]
    assert {i["sql"] for i in items} == {'DROP TABLE "iceberg"."raw"."dead"', 'DROP VIEW "iceberg"."stg"."view_dead"'}
    assert ("iceberg.raw.dead", "lifecycle", "scheduled_drop") in gov.tags
    assert ("iceberg.raw.dead", "drop_planned_for", day.isoformat()) in gov.tags


async def test_schedule_drop_without_releases_only_tags():
    ctx, gov, _, _ = act_ctx(releases=False)
    res = await do(ctx, "schedule_drop", ["iceberg.raw.dead"], planned_for=datetime.now(UTC).date())
    assert res["mode"] == "tag_only" and res["release"] is None and res["results"][0]["ok"]
    assert ("iceberg.raw.dead", "lifecycle", "scheduled_drop") in gov.tags


async def test_schedule_drop_validates_date_and_force_overrides_blockers():
    ctx, gov, _, _ = act_ctx()
    with pytest.raises(ValueError):
        await do(ctx, "schedule_drop", ["iceberg.raw.dead"], planned_for=date(2020, 1, 1))
    res = await do(ctx, "schedule_drop", ["iceberg.mart.old"], planned_for=datetime.now(UTC).date(), force=True)
    assert res["results"][0]["ok"]


async def test_keep_clears_lifecycle_and_missing_gov_fails_cleanly():
    ctx, gov, _, _ = act_ctx()
    res = await do(ctx, "keep", ["iceberg.raw.dead"])
    assert res["results"][0]["ok"] and ("iceberg.raw.dead", "keep", "true") in gov.tags
    bare = make_ctx(db=estate())
    res = await do(bare, "deprecate", ["iceberg.raw.dead"])
    assert not res["results"][0]["ok"] and "gov_tags" in res["results"][0]["error"]


# ------------------------------------------------------------------------------------------ http
async def test_http_overview_datasets_cleanup_and_config():
    db = estate()
    async with app_client(["dataset_heat"], db=db, user="admin", admins="admin") as c:
        ov = (await c.get("/api/v1/dataset_heat/overview")).json()
        assert ov["counts"]["hot"] == 1
        lst = (await c.get("/api/v1/dataset_heat/datasets", params={"rating": "cold", "min_idle_days": 60})).json()
        assert lst["total"] == len(lst["items"]) >= 2 and all(i["rating"] == "cold" for i in lst["items"])
        one = (await c.get("/api/v1/dataset_heat/datasets/iceberg.mart.hot")).json()
        assert one["fqn"] == "iceberg.mart.hot" and "blockers" in one
        assert (await c.get("/api/v1/dataset_heat/datasets/iceberg.nope.nope")).status_code == 404
        cl = (await c.get("/api/v1/dataset_heat/cleanup", params={"idle_days": 60})).json()
        assert cl["summary"]["safe"] == 3 and cl["items"][0]["safe"]
        cfg = (await c.get("/api/v1/dataset_heat/config")).json()
        assert cfg["config"]["idle_days"] == 60
        bad = await c.put("/api/v1/dataset_heat/config", json={"bogus": 1})
        assert bad.status_code == 422
        ok = await c.put("/api/v1/dataset_heat/config", json={"idle_days": 45})
        assert ok.status_code == 200 and ok.json()["config"]["idle_days"] == 45


async def test_http_permissions_for_actions_and_config():
    async with app_client(["dataset_heat"], db=estate(), user="bob", admins="admin") as c:
        assert (await c.put("/api/v1/dataset_heat/config", json={"idle_days": 5})).status_code == 403
        assert (await c.post("/api/v1/dataset_heat/refresh")).status_code == 403
        r = await c.post("/api/v1/dataset_heat/actions", json={
            "action": "schedule_drop", "fqns": ["iceberg.raw.dead"], "planned_for": "2030-01-01"})
        assert r.status_code == 403
        r = await c.post("/api/v1/dataset_heat/actions", json={"action": "keep", "fqns": ["iceberg.raw.dead"]})
        assert r.status_code == 200 and r.json()["results"][0]["ok"] is False  # gov_tags absent in this app


# ------------------------------------------------------------------------------------------ system exclusion
@pytest.mark.parametrize("f,out", [
    ("iceberg.system.iceberg_tables", True), ("hive.system.x", True), ("iceberg.information_schema.tables", True),
    ("system.runtime.queries", True), ("jmx.current.t", True), ("iceberg.console_meta.workflow_runs", True),
    ("iceberg.mart.orders$snapshots", True), ("iceberg.mart.orders", False), ("src_pg.public.orders", False),
])
def test_is_excluded(f, out):
    assert exclusion.is_excluded(f) is out


async def test_inventory_never_lists_system_or_metadata_objects():
    t = FakeTrino()
    t.when(r"system\.metadata\.catalogs", ["c", "k"], [["iceberg", "iceberg"], ["jmx", "jmx"]])
    t.when(r'"iceberg"\.information_schema\.tables', ["s", "n", "t"],
           [["system", "iceberg_tables", "BASE TABLE"], ["mart", "o$snapshots", "BASE TABLE"],
            ["console_meta", "workflow_runs", "BASE TABLE"], ["mart", "o", "BASE TABLE"]])
    db = FakeDb()
    res = await inventory.refresh(make_ctx(db=db, trino=t), CFG, set())
    assert res["objects"] == 1
    rows = [c[1] for c in db.executed if "INSERT INTO dataset_heat_objects" in c[0]]
    assert {r[0] for r in rows} == {"iceberg.mart.o"}
    sql = next(c["sql"] for c in t.calls if "information_schema.tables" in c["sql"])
    assert "'system'" in sql and "'console_meta'" in sql and "$" in sql
    assert db.calls("DELETE FROM dataset_heat_daily") and db.calls("DELETE FROM dataset_heat_objects")


async def test_stored_system_rows_never_reach_ratings_or_cleanup():
    objs = [obj("iceberg.system.iceberg_tables"), obj("iceberg.mart.hot"), obj("iceberg.mart.x$files")]
    aggs = [agg("iceberg.system.iceberg_tables"), agg("iceberg.mart.hot", 40, 100, 300, 0.1),
            agg("iceberg.console_meta.workflow_runs")]
    ctx = make_ctx(db=make_db(objs, aggs))
    rows, meta = await service.build_rows(ctx, CFG, NOW)
    assert [r["fqn"] for r in rows] == ["iceberg.mart.hot"]
    cl = await service.candidates(ctx, rows, meta, CFG, idle_days=None, min_bytes=0, safe_only=False, sort="safe",
                                  limit=100, q=None, schema=None)
    assert all("system" not in str(c["fqn"]) for c in cl["items"])


async def test_recompute_purges_stored_rows():
    db = FakeDb()
    await exclusion.purge(db)
    daily = next(c for c in db.executed if "DELETE FROM dataset_heat_daily" in c[0])
    assert "system" in daily[1][0] and "system" in daily[1][1] and "console_meta" in daily[1][1]
