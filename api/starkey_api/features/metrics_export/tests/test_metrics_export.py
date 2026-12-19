"""metrics_export unit tests: exposition format, family builders, collect() and the endpoint (fake DB and registry)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest

from starkey_api.features.metrics_export.exposition import Family, render, sample_count
from starkey_api.features.metrics_export.service import (
    STALE_SAMPLE_S,
    cluster_families,
    collect,
    query_families,
)
from starkey_api.testing.db import FakeDb, app_client, make_ctx

NOW = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
LABEL = r'[a-zA-Z_][a-zA-Z0-9_]*="(\\.|[^"\\])*"'
LINE_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*(\{" + LABEL + r"(," + LABEL + r")*\})? \S+$")


class FakeClusterService:
    def __init__(self, sample=None, error: Exception | None = None) -> None:
        self.sample = sample
        self.error = error

    async def latest_sample(self):
        if self.error is not None:
            raise self.error
        return self.sample


def healthy_sample(ts: datetime = NOW, **over):
    base = {
        "ts": ts,
        "active_nodes": 2,
        "running": 3,
        "queued": 1,
        "blocked": 0,
        "failed_1m": 0,
        "finished_1m": 9,
        "heap_used_bytes": 1024,
        "heap_max_bytes": 4096,
        "cpu_load": 0.1,
        "up": True,
    }
    base.update(over)
    return base


def families_by_name(fams):
    return {f.name: f for f in fams}


# ---------------------------------------------------------------- exposition


def test_render_gauge_with_labels_and_help_type_lines():
    fam = Family("starkey_demo", "A demo\nwith a newline and \\ slash", "gauge")
    fam.add(3, state="running")
    fam.add(None, state="skipped")  # no data: not emitted
    fam.add(float("nan"), state="nan")
    text = render([fam])
    lines = text.splitlines()
    assert lines[0] == "# HELP starkey_demo A demo\\nwith a newline and \\\\ slash"
    assert lines[1] == "# TYPE starkey_demo gauge"
    assert lines[2] == 'starkey_demo{state="running"} 3'
    assert lines[3] == 'starkey_demo{state="nan"} NaN'
    assert "skipped" not in text
    assert text.endswith("\n")


def test_render_escapes_label_values():
    fam = Family("starkey_x", "x")
    fam.add(1, state='a"b\\c\nd')
    assert 'starkey_x{state="a\\"b\\\\c\\nd"} 1' in render([fam])


def test_render_number_formats():
    fam = Family("starkey_n", "n")
    fam.add(0.25)
    fam.add(2.0)
    fam.add(1.5e20)
    values = [line.rsplit(" ", 1)[1] for line in render([fam]).splitlines() if not line.startswith("#")]
    assert values == ["0.25", "2", "1.5e+20"]


def test_render_rejects_bad_names_and_types():
    with pytest.raises(ValueError):
        render([Family("bad-name", "x")])
    with pytest.raises(ValueError):
        render([Family("starkey_ok", "x", "histogram")])
    bad_label = Family("starkey_ok", "x")
    bad_label.add(1, **{"bad-label": "v"})
    with pytest.raises(ValueError):
        render([bad_label])


def test_render_summary_emits_quantile_sum_and_count():
    fam = Family("starkey_w", "w", type="summary")
    fam.add(1.5, quantile="0.95")
    fam.add_part("_sum", 10)
    fam.add_part("_count", 4)
    lines = [ln for ln in render([fam]).splitlines() if not ln.startswith("#")]
    assert lines == ['starkey_w{quantile="0.95"} 1.5', "starkey_w_sum 10", "starkey_w_count 4"]


def test_sample_count_counts_only_families_with_samples():
    a = Family("a", "a")
    a.add(1)
    b = Family("b", "b")
    assert sample_count([a, b]) == 1


# ---------------------------------------------------------------- family builders


def test_cluster_families_fresh_healthy_sample():
    fams = families_by_name(cluster_families(healthy_sample(), now=NOW + timedelta(seconds=20)))
    assert fams["starkey_trino_up"].samples == [({}, 1.0)]
    queries = {lbl["state"]: v for lbl, v in fams["starkey_trino_queries"].samples}
    assert queries == {"running": 3.0, "queued": 1.0, "blocked": 0.0}
    assert fams["starkey_trino_active_nodes"].samples == [({}, 2.0)]
    assert fams["starkey_trino_heap_used_bytes"].samples == [({}, 1024.0)]


def test_cluster_families_down_or_stale_or_missing_marks_up_zero():
    down = families_by_name(cluster_families(healthy_sample(up=False), now=NOW))
    assert down["starkey_trino_up"].samples == [({}, 0.0)]

    stale_ts = NOW - timedelta(seconds=STALE_SAMPLE_S + 1)
    stale = families_by_name(cluster_families(healthy_sample(ts=stale_ts), now=NOW))
    assert stale["starkey_trino_up"].samples == [({}, 0.0)]

    missing = families_by_name(cluster_families(None, now=NOW))
    assert missing["starkey_trino_up"].samples == [({}, 0.0)]
    assert missing["starkey_trino_queries"].samples == []


def test_query_families_counts_ratio_and_p95():
    fams = families_by_name(
        query_families({"finished": 8, "failed": 2, "running": 1}, {"p95": 12.5, "n": 5, "total": 20.0}, 5)
    )
    events = {lbl["state"]: v for lbl, v in fams["starkey_query_events_total"].samples}
    assert events == {"failed": 2.0, "finished": 8.0, "running": 1.0}
    wall = fams["starkey_query_wall_seconds"]
    assert wall.type == "summary"
    assert wall.samples == [({"quantile": "0.95"}, 12.5)]
    assert wall.parts == [("_sum", {}, 20.0), ("_count", {}, 5.0)]
    assert fams["starkey_query_failure_ratio"].samples == [({}, 0.2)]


def test_query_families_no_terminal_events_gives_zero_ratio_and_no_p95():
    fams = families_by_name(query_families({}, None))
    assert fams["starkey_query_failure_ratio"].samples == [({}, 0.0)]
    assert fams["starkey_query_wall_seconds"].samples == []
    assert fams["starkey_query_wall_seconds"].parts == []


# ---------------------------------------------------------------- collect()


def _ctx_with(db: FakeDb, cluster: object | None):
    ctx = make_ctx(db=db)
    if cluster is not None:
        ctx.registry.register("service", "cluster_overview", cluster)
    return ctx


def _standard_db(*, incidents_present=True, incidents_open=2) -> FakeDb:
    db = FakeDb()
    db.when(r"GROUP BY 1", [{"state": "FINISHED", "n": 4}, {"state": "FAILED", "n": 1}])
    db.when(r"percentile_cont", [{"p95": 7.25, "n": 5, "total": 20.0}])
    db.when(r"to_regclass", [{"present": incidents_present}])
    db.when(r"count\(\*\) FROM incidents_open", [{"n": incidents_open}])
    return db


async def test_collect_exports_all_families_when_everything_is_installed():
    ctx = _ctx_with(_standard_db(), FakeClusterService(healthy_sample(ts=datetime.now(UTC))))
    fams = families_by_name(await collect(ctx))
    assert "starkey_incidents_open" in fams
    assert fams["starkey_incidents_open"].samples == [({}, 2.0)]
    assert fams["starkey_query_failure_ratio"].samples == [({}, 0.2)]
    assert fams["starkey_query_wall_seconds"].samples == [({"quantile": "0.95"}, 7.25)]
    assert ("_count", {}, 5.0) in fams["starkey_query_wall_seconds"].parts
    assert fams["starkey_trino_up"].samples == [({}, 1.0)]


async def test_collect_query_sql_excludes_internal_rows_and_uses_the_window():
    db = _standard_db()
    await collect(_ctx_with(db, None))
    events_sql = [sql for sql, args in db.calls(r"GROUP BY 1")]
    assert events_sql and "NOT internal" in events_sql[0] and "interval '1 minute'" in events_sql[0]
    assert db.calls(r"GROUP BY 1")[0][1] == (5,)
    p95_sql = db.calls(r"percentile_cont")[0][0]
    assert "NOT internal" in p95_sql and "wall_s IS NOT NULL" in p95_sql


async def test_collect_skips_incidents_when_the_view_is_absent_and_never_creates_it():
    db = _standard_db(incidents_present=False)
    fams = families_by_name(await collect(_ctx_with(db, None)))
    assert "starkey_incidents_open" not in fams
    assert not db.calls(r"CREATE\s+(TABLE|VIEW|SCHEMA)")
    assert not db.calls(r"count\(\*\) FROM incidents_open")


async def test_collect_without_cluster_service_still_exports_query_families():
    fams = families_by_name(await collect(_ctx_with(_standard_db(), None)))
    assert fams["starkey_trino_up"].samples == [({}, 0.0)]
    assert "starkey_query_events_total" in fams


async def test_collect_degrades_when_cluster_read_raises():
    cluster = FakeClusterService(error=RuntimeError("boom"))
    fams = families_by_name(await collect(_ctx_with(_standard_db(), cluster)))
    assert fams["starkey_trino_up"].samples == [({}, 0.0)]
    assert fams["starkey_query_failure_ratio"].samples == [({}, 0.2)]


# ---------------------------------------------------------------- endpoint


async def test_prometheus_endpoint_returns_valid_exposition_with_enough_metrics():
    db = _standard_db()
    ctx = _ctx_with(db, FakeClusterService(healthy_sample(ts=datetime.now(UTC))))
    async with app_client(["metrics_export"], ctx=ctx) as client:
        resp = await client.get("/api/v1/metrics_export/prometheus")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain; version=0.0.4")
    body = resp.text
    data_lines = [ln for ln in body.splitlines() if ln and not ln.startswith("#")]
    assert data_lines and all(LINE_RE.match(ln) for ln in data_lines), data_lines
    names = {re.match(r"[a-zA-Z_:][a-zA-Z0-9_:]*", ln).group(0) for ln in data_lines}
    for required in (
        "starkey_trino_queries",
        "starkey_trino_active_nodes",
        "starkey_trino_heap_used_bytes",
        "starkey_query_events_total",
        "starkey_query_wall_seconds",
        "starkey_query_failure_ratio",
        "starkey_incidents_open",
    ):
        assert required in names
    assert len(names) >= 6


async def test_prometheus_endpoint_returns_503_when_the_db_fails():
    db = FakeDb().when(r"GROUP BY 1", error=RuntimeError("db down"))
    ctx = _ctx_with(db, None)
    async with app_client(["metrics_export"], ctx=ctx) as client:
        resp = await client.get("/api/v1/metrics_export/prometheus")
    assert resp.status_code == 503
    assert "db down" not in resp.text


async def test_feature_descriptor_is_discoverable_and_optional_only():
    from starkey_api.features.metrics_export import FEATURE

    assert FEATURE.id == "metrics_export"
    assert FEATURE.router is not None
    assert FEATURE.requires == []
    assert FEATURE.workers == []
    assert FEATURE.migrations_dir is None
