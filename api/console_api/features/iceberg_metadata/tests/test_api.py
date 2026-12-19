"""Unit tests for the iceberg_metadata API with FakeTrino (no live Trino needed)."""

from __future__ import annotations

from console_api.core.trino import TrinoError
from console_api.testing import FakeTrino, app_client

PATH = "/api/v1/iceberg_metadata"
FILE_COLS = [
    ("total_files", "bigint"),
    ("total_bytes", "bigint"),
    ("total_records", "bigint"),
    ("small_files", "bigint"),
]


def _fake(*rules: tuple) -> FakeTrino:
    f = FakeTrino()
    f.when(r"system\.metadata\.catalogs", ["connector_name"], [["iceberg"]])
    for pattern, cols, rows in rules:
        f.when(pattern, cols, rows)
    return f


def _ref_sql(fake: FakeTrino, needle: str) -> list[str]:
    return [c["sql"] for c in fake.calls if needle in c["sql"]]


async def test_kind_rows_orders_files_by_size_and_returns_columns():
    fake = _fake(
        (r"\$files", [("file_path", "varchar"), ("file_size_in_bytes", "bigint")], [["s3://a", 2000], ["s3://b", 10]])
    )
    async with app_client(["iceberg_metadata"], user="alice", trino=fake) as client:
        r = await client.get(f"{PATH}/iceberg/demo/t/files")
    assert r.status_code == 200
    body = r.json()
    assert body["columns"] == [
        {"name": "file_path", "type": "varchar"},
        {"name": "file_size_in_bytes", "type": "bigint"},
    ]
    assert body["rows"] == [["s3://a", 2000], ["s3://b", 10]]
    (sql,) = _ref_sql(fake, "$files")
    assert 'FROM "iceberg"."demo"."t$files"' in sql
    assert "ORDER BY file_size_in_bytes DESC" in sql
    assert "LIMIT 200" in sql and "OFFSET 0" in sql
    file_calls = [c for c in fake.calls if "$files" in c["sql"]]
    assert file_calls[0]["user"] == "alice"
    assert file_calls[0]["source"] == "console-internal"


async def test_snapshots_and_history_ordering_and_paging():
    fake = _fake(
        (r"\$snapshots", [("snapshot_id", "bigint")], [[1]]), (r"\$history", [("snapshot_id", "bigint")], [[1]])
    )
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        r = await client.get(f"{PATH}/iceberg/demo/t/snapshots", params={"limit": 5, "offset": 10})
        assert r.status_code == 200
        r2 = await client.get(f"{PATH}/iceberg/demo/t/history")
        assert r2.status_code == 200
    snap_sql = _ref_sql(fake, "$snapshots")[0]
    assert "ORDER BY committed_at DESC" in snap_sql
    assert "OFFSET 10 LIMIT 5" in snap_sql
    assert "ORDER BY made_current_at DESC" in _ref_sql(fake, "$history")[0]


async def test_every_allowed_kind_is_queried():
    kinds = [
        "snapshots",
        "history",
        "files",
        "partitions",
        "manifests",
        "refs",
        "properties",
        "metadata_log_entries",
        "entries",
    ]
    fake = _fake(*[(rf"\${k}", [("x", "varchar")], [["v"]]) for k in kinds])
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        for k in kinds:
            r = await client.get(f"{PATH}/iceberg/demo/t/{k}")
            assert r.status_code == 200, k
            assert r.json()["rows"] == [["v"]]


async def test_invalid_kind_and_identifiers_are_400():
    fake = _fake()
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        assert (await client.get(f"{PATH}/iceberg/demo/t/all_manifests")).status_code == 400
        assert (await client.get(f"{PATH}/iceberg/demo/t/bogus")).status_code == 400
        assert (await client.get(f"{PATH}/iceberg/demo/a%3Bb/files")).status_code == 400
        assert (await client.get(f"{PATH}/iceberg/demo/t%24snapshots/files")).status_code == 400
        assert (await client.get(f"{PATH}/iceberg/demo/a%22b/files")).status_code == 400
    assert not fake.calls  # rejected before any Trino call


async def test_non_iceberg_catalog_is_404():
    fake = FakeTrino().when(r"system\.metadata\.catalogs", ["connector_name"], [["tpch"]])
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        assert (await client.get(f"{PATH}/tpch/tiny/orders/files")).status_code == 404
        assert (await client.get(f"{PATH}/tpch/tiny/orders/summary")).status_code == 404


async def test_unknown_catalog_is_404():
    fake = FakeTrino().when(r"system\.metadata\.catalogs", ["connector_name"], [])
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        assert (await client.get(f"{PATH}/nope/demo/t/files")).status_code == 404


async def test_missing_table_maps_to_404():
    fake = FakeTrino().when(r"system\.metadata\.catalogs", ["connector_name"], [["iceberg"]])
    fake.when(r"\$files", error=TrinoError("Table does not exist", "TABLE_NOT_FOUND", "USER_ERROR"))
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        r = await client.get(f"{PATH}/iceberg/demo/missing/files")
    assert r.status_code == 404


async def test_other_trino_error_maps_to_400():
    fake = FakeTrino().when(r"system\.metadata\.catalogs", ["connector_name"], [["iceberg"]])
    fake.when(r"\$refs", error=TrinoError("boom", "GENERIC_INTERNAL_ERROR", "INTERNAL"))
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        assert (await client.get(f"{PATH}/iceberg/demo/t/refs")).status_code == 400


async def test_limit_above_max_is_rejected():
    fake = _fake()
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        assert (await client.get(f"{PATH}/iceberg/demo/t/files", params={"limit": 1001})).status_code == 422


async def test_no_trino_is_503():
    async with app_client(["iceberg_metadata"], trino=None) as client:
        assert (await client.get(f"{PATH}/iceberg/demo/t/files")).status_code == 503


async def test_summary_aggregates_current_snapshot():
    fake = _fake(
        (
            r"\$snapshots",
            [("snapshot_count", "bigint"), ("last_commit_at", "varchar"), ("last_data_commit_at", "varchar")],
            [[3, "2026-01-03 UTC", "2026-01-02 UTC"]],
        ),
        (
            r"\$files",
            [
                ("total_files", "bigint"),
                ("total_bytes", "bigint"),
                ("total_records", "bigint"),
                ("small_files", "bigint"),
            ],
            [[4, 1000, 50, 3]],
        ),
        (r"\$partitions", [("partitions", "bigint")], [[2]]),
    )
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        r = await client.get(f"{PATH}/iceberg/demo/t/summary")
    assert r.status_code == 200
    assert r.json() == {
        "iceberg": True,
        "backing_table": None,
        "snapshot_count": 3,
        "last_commit_at": "2026-01-03 UTC",
        "last_data_commit_at": "2026-01-02 UTC",
        "total_files": 4,
        "total_bytes": 1000,
        "total_records": 50,
        "avg_file_bytes": 250,
        "small_files": 3,
        "partitions": 2,
    }
    files_sql = _ref_sql(fake, "$files")[0]
    assert "count_if(file_size_in_bytes < 33554432)" in files_sql
    snap_sql = _ref_sql(fake, "$snapshots")[0]
    assert "('append', 'overwrite', 'delete')" in snap_sql


async def test_summary_empty_table_has_zero_average():
    fake = _fake(
        (
            r"\$snapshots",
            [("snapshot_count", "bigint"), ("last_commit_at", "varchar"), ("last_data_commit_at", "varchar")],
            [[0, None, None]],
        ),
        (r"\$files", FILE_COLS, [[0, 0, 0, 0]]),
        (r"\$partitions", [("partitions", "bigint")], [[0]]),
    )
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        body = (await client.get(f"{PATH}/iceberg/demo/t/summary")).json()
    assert body["avg_file_bytes"] == 0
    assert body["last_commit_at"] is None
    assert body["total_records"] == 0


async def test_summary_route_is_not_shadowed_by_kind_route():
    fake = _fake(
        (
            r"\$snapshots",
            [("snapshot_count", "bigint"), ("last_commit_at", "varchar"), ("last_data_commit_at", "varchar")],
            [[1, None, None]],
        ),
        (r"\$files", FILE_COLS, [[1, 5, 0, 0]]),
        (r"\$partitions", [("partitions", "bigint")], [[1]]),
    )
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        r = await client.get(f"{PATH}/iceberg/demo/t/summary")
    assert r.status_code == 200 and "avg_file_bytes" in r.json()


async def test_snapshot_diff_against_parent_by_default():
    fake = _fake(
        (
            r"snapshot_id = 2\b",
            [("snapshot_id", "bigint"), ("parent_id", "bigint"), ("summary", "map")],
            [[2, 1, {"added-records": "25", "total-records": "50", "operation": "append"}]],
        ),
        (
            r"snapshot_id = 1\b",
            [("snapshot_id", "bigint"), ("parent_id", "bigint"), ("summary", "map")],
            [[1, None, {"total-records": "25", "added-records": "25", "engine": "trino"}]],
        ),
    )
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        r = await client.get(f"{PATH}/iceberg/demo/t/snapshots/2/diff")
    assert r.status_code == 200
    body = r.json()
    assert body["against"] == 1
    assert body["changed"] == {"total-records": {"from": "25", "to": "50"}}
    assert body["added"] == {"operation": "append"}
    assert body["removed"] == {"engine": "trino"}


async def test_snapshot_diff_explicit_against_and_missing_snapshot():
    fake = _fake(
        (
            r"snapshot_id = 9\b",
            [("snapshot_id", "bigint"), ("parent_id", "bigint"), ("summary", "map")],
            [[9, 8, {"a": "1"}]],
        ),
        (
            r"snapshot_id = 7\b",
            [("snapshot_id", "bigint"), ("parent_id", "bigint"), ("summary", "map")],
            [[7, None, {"a": "1"}]],
        ),
    )
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        r = await client.get(f"{PATH}/iceberg/demo/t/snapshots/9/diff", params={"against": 7})
        assert r.status_code == 200
        assert r.json()["changed"] == {} and r.json()["against"] == 7
        assert (await client.get(f"{PATH}/iceberg/demo/t/snapshots/12/diff")).status_code == 404


async def test_snapshot_ids_above_js_safe_range_are_strings():
    big = 7348063955527343290
    fake = _fake((r"\$snapshots", [("snapshot_id", "bigint"), ("parent_id", "bigint")], [[big, None]]))
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        body = (await client.get(f"{PATH}/iceberg/demo/t/snapshots")).json()
    assert body["rows"] == [[str(big), None]]
    small = _fake((r"\$snapshots", [("snapshot_id", "bigint")], [[42]]))
    async with app_client(["iceberg_metadata"], trino=small) as client:
        assert (await client.get(f"{PATH}/iceberg/demo/t/snapshots")).json()["rows"] == [[42]]


def _mv_fake(definition: str = 'SELECT * FROM "iceberg"."acme"."exec_kpi__v5"') -> FakeTrino:
    fake = _fake()
    fake.when(r'"exec_kpi\$', error=TrinoError("Table does not exist", "TABLE_NOT_FOUND", "USER_ERROR"))
    fake.when(r'"exec_kpi__v5\$snapshots"', [("snapshot_id", "bigint")], [[4004262296313936964]])
    fake.when(r"information_schema\.tables", ["table_type"], [["VIEW"]])
    fake.when(r"information_schema\.views", ["view_definition"], [[definition]])
    return fake


async def test_mv_view_resolves_to_live_backing_table():
    fake = _mv_fake()
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        r = await client.get(f"{PATH}/iceberg/acme/exec_kpi/snapshots")
    assert r.status_code == 200
    body = r.json()
    assert body["backing_table"] == "exec_kpi__v5"
    assert body["rows"] == [["4004262296313936964"]]


async def test_plain_view_summary_is_not_an_error():
    fake = _mv_fake("SELECT a FROM iceberg.acme.other")
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        r = await client.get(f"{PATH}/iceberg/acme/exec_kpi/summary")
        r2 = await client.get(f"{PATH}/iceberg/acme/exec_kpi/files")
    assert r.status_code == 200
    assert r.json()["iceberg"] is False
    assert r2.status_code == 404 and "Not an Iceberg table" in r2.json()["detail"]


def test_diff_schemas_detects_rename_add_drop_and_type_change():
    from console_api.features.iceberg_metadata.router import build_schema_events, diff_schemas

    v1 = {1: ("acctbal", "double"), 2: ("name", "string"), 3: ("old", "int")}
    v2 = {1: ("account_balance", "decimal(12, 2)"), 2: ("name", "string"), 4: ("new", "int")}
    kinds = {(c["change"], c["column"]) for c in diff_schemas(v1, v2)}
    assert kinds == {
        ("renamed", "account_balance"),
        ("type_changed", "account_balance"),
        ("added", "new"),
        ("dropped", "old"),
    }
    events = build_schema_events(
        [
            {"at": "t1", "file": "f1", "schema_id": 0, "fields": v1},
            {"at": "t2", "file": "f2", "schema_id": 0, "fields": v1},
            {"at": "t3", "file": "f3", "schema_id": 0, "fields": v2},
        ]
    )
    assert [e["at"] for e in events] == ["t1", "t3"]
    assert events[0]["changes"] == []


async def test_schema_history_reads_metadata_files(monkeypatch):
    import importlib

    r = importlib.import_module("console_api.features.iceberg_metadata.router")

    metas = {
        "s3://w/a.json": {
            "current-schema-id": 0,
            "schemas": [{"schema-id": 0, "fields": [{"id": 1, "name": "acctbal", "type": "double"}]}],
        },
        "s3://w/b.json": {
            "current-schema-id": 0,
            "schemas": [{"schema-id": 0, "fields": [{"id": 1, "name": "account_balance", "type": "double"}]}],
        },
    }
    monkeypatch.setattr(r, "_s3_client", lambda ctx: None)
    monkeypatch.setattr(r, "_read_metadata_json", lambda client, uri: metas[uri])
    fake = _fake(
        (
            r"metadata_log_entries",
            [("timestamp", "varchar"), ("file", "varchar"), ("latest_schema_id", "integer")],
            [["2026-01-02", "s3://w/b.json", 0], ["2026-01-01", "s3://w/a.json", 0]],
        )
    )
    async with app_client(["iceberg_metadata"], trino=fake) as client:
        resp = await client.get(f"{PATH}/iceberg/demo/t/schema_history")
    assert resp.status_code == 200
    body = resp.json()
    assert body["last_schema_change_at"] == "2026-01-02"
    assert body["events"][0]["changes"] == [
        {"change": "renamed", "column": "account_balance", "from": "acctbal", "to": "account_balance"}
    ]
    assert body["current_schema_id"] == 0
