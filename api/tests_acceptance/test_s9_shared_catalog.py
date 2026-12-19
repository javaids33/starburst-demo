"""S9.shared_catalog: the persona's estate (1000+ objects, scheduled MVs, dbt import, 90-day power-law usage).

Needs `scripts/seed/shared_catalog.py` to have run (tc.sh seed --demo). Asserts through the public API and Trino only;
the expected object names come from the seeder's deterministic plan (scripts/seed/shared_catalog.py::build_catalog).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "seed"))
sys.path.insert(0, str(REPO / "scripts" / "traffic"))
import shared_catalog as sc  # noqa: E402

pytestmark = pytest.mark.acceptance
TAG = sc.SEED_TAG


@pytest.fixture(scope="module")
def plan() -> list[sc.Obj]:
    return sc.build_catalog(7)


def _events(api, **params) -> dict:
    return api.json_ok("GET", "/api/v1/query_events", params={"tag": TAG, "limit": 1, **params})


def test_catalog_has_a_thousand_objects_across_domain_layer_schemas(api, trino, plan, evidence):
    ev = evidence("S2.2")
    schemas = sorted({o.schema for o in plan})
    in_list = ", ".join(f"'{s}'" for s in schemas)
    rows = trino(
        "SELECT table_type, count(*) FROM iceberg.information_schema.tables "
        f"WHERE table_schema IN ({in_list}) GROUP BY 1")["rows"]
    counts = {r[0]: int(r[1]) for r in rows}
    ev.data("counts", counts)
    total = sum(counts.values())
    assert len(schemas) >= 24
    assert total >= 1000, counts
    assert 0.6 <= counts.get("BASE TABLE", 0) / total <= 0.8, counts
    assert 0.18 <= counts.get("VIEW", 0) / total <= 0.4, counts


def test_ten_managed_mvs_with_their_own_cron_schedules(api, evidence, wait_until):
    ev = evidence("S2.1", "S1.3")
    want = {m["name"]: m for m in sc.MV_SPECS}
    mvs = {m["name"]: m for m in api.json_ok("GET", "/api/v1/managed_mv/mvs")["items"] if m["name"] in want}
    assert set(mvs) == set(want)
    assert all(m["live_version"] for m in mvs.values()), {n: m["live_version"] for n, m in mvs.items()}
    assert len({m["team"] for m in mvs.values()}) >= 6 and len({m["owner"] for m in mvs.values()}) >= 8
    sched = api.json_ok("GET", "/api/v1/schedules/schedules", params={"target_type": "mv", "limit": 500})["items"]
    by_target = {s["target_id"]: s for s in sched}
    crons = {}
    for name, spec in want.items():
        s = by_target.get(str(mvs[name]["id"]))
        if spec["cron"]:
            assert s is not None and s["cron"] == spec["cron"], (name, s)
            crons[name] = s["cron"]
        else:
            assert s is None or not s.get("enabled", True), (name, s)
    ev.data("crons", crons)
    assert {"*/15 * * * *", "0 * * * *", "0 6 * * *"} <= set(crons.values())
    assert len(crons) >= 8


def test_dbt_project_imported_with_dag(api, evidence):
    ev = evidence("S1.4")
    batches = [b for b in api.json_ok("GET", "/api/v1/import_dbt/batches")["items"] if b["project"] == sc.DBT_PROJECT]
    assert batches and batches[0]["state"] == "applied"
    ev.data("summary", batches[0]["summary"])
    assert batches[0]["summary"]["managed_mvs"] >= 6 and batches[0]["summary"]["dag_edges"] >= 8
    dags = {d["name"]: d for d in api.json_ok("GET", "/api/v1/dags/dags")["items"]}
    assert "shared_dbt_nightly" in dags


def test_owner_team_contacts_on_most_objects_with_schema_inheritance(api, plan, evidence):
    ev = evidence("S7.1")
    sample = [o for o in plan if not o.skip_meta][::50]
    for o in sample:
        eff = api.json_ok("GET", f"/api/v1/gov_tags/objects/{o.fqn}/effective")["contacts"]
        assert eff["owner"]["value"] == o.owner and eff["team"]["value"] == o.team, (o.fqn, eff)
    inherit = next(o for o in plan if o.skip_meta)
    eff = api.json_ok("GET", f"/api/v1/gov_tags/objects/{inherit.fqn}/effective")["contacts"]
    ev.data("inherit_only", {"fqn": inherit.fqn, "effective": eff})
    assert eff["team"]["inherited_from"] == f"iceberg.{inherit.schema}"
    tags = {t["key"]: t["value"] for t in api.json_ok("GET", f"/api/v1/gov_tags/objects/{sample[0].fqn}/tags")["items"]}
    assert tags["domain"] == sample[0].domain and tags["layer"] == sample[0].layer


def test_usage_backfill_users_tools_and_joins(api, evidence):
    ev = evidence("S3.6")
    total = _events(api)["total"]
    ev.data("events", total)
    assert total >= 15000, total
    missing_users = [u for u, _ in sc.all_users() if _events(api, user=u)["total"] == 0]
    assert len(sc.all_users()) >= 40 and len(missing_users) <= 2, missing_users
    missing_tools = [t for t in sc.TOOLS if _events(api, source=t)["total"] == 0]
    assert len(sc.TOOLS) >= 15 and not missing_tools, missing_tools
    joins = _events(api, q=" JOIN ")["total"]
    assert joins >= total * 0.05
    sample = api.json_ok("GET", "/api/v1/query_events", params={"tag": TAG, "q": " JOIN ", "limit": 5})["items"]
    for row in sample:
        assert row["input_tables"], row["sql"]
        assert " ON l." in row["sql"] and " = r." in row["sql"]


def test_usage_is_power_law_with_hot_cold_and_abandoned_tables(api, plan, evidence, wait_until):
    ev = evidence("S3.6", "S4.4")
    hot = [o for o in plan if o.role == "hot"]
    reads = {o.fqn: _events(api, table=o.fqn)["total"] for o in hot}
    ev.data("hot_reads", reads)
    assert sum(1 for n in reads.values() if n >= 50) >= len(hot) * 0.7, reads
    abandoned = [o for o in plan if o.role == "abandoned"][:10]
    for o in abandoned:
        assert _events(api, table=o.fqn, since="100d")["total"] == 0, o.fqn
    huge = [o for o in plan if o.role == "huge_cold"]
    for o in huge:
        assert _events(api, table=o.fqn, since="55d")["total"] == 0, o.fqn
    try:  # the ingest queue may still be draining right after a seed run
        wait_until(lambda: _events(api, until="120d")["total"] > 0, timeout=120, interval=5, desc="abandoned-table tail events")
    except (AssertionError, pytest.fail.Exception):
        pass
    old = _events(api, until="120d")["total"]
    if old == 0:
        pytest.skip("events older than 120 days are gone: set CONSOLE_EVENT_RETENTION_DAYS>=200 on the api (default 30 purges them hourly)")
    assert sum(1 for o in abandoned if _events(api, table=o.fqn)["total"] >= 1) >= 5
