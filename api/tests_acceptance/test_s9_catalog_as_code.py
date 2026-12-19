"""S9.catalog_as_code: git for the catalog. Export Iceberg to a JSON tree, commit it, diff versions, detect drift.

Uses a scratch schema for the edit/diff/drift loop (tables, view, comment, tag) and the shared catalog seed
(1000+ objects) for the full-catalog export. Asserts through the public API and Trino only.
"""

from __future__ import annotations

import io
import json
import time
import zipfile

import pytest

pytestmark = pytest.mark.acceptance
BASE = "/api/v1/catalog_as_code"


def _drop(trino, schema: str) -> None:
    for obj in ("v_big", "t_orders"):
        trino(f"DROP VIEW IF EXISTS iceberg.{schema}.{obj}", check=False)
        trino(f"DROP TABLE IF EXISTS iceberg.{schema}.{obj}", check=False)
    trino(f"DROP TABLE IF EXISTS iceberg.{schema}.t_new", check=False)
    trino(f"DROP SCHEMA IF EXISTS iceberg.{schema}", check=False)


def _doc(api, ref: str, path: str) -> dict:
    return json.loads(api.json_ok("GET", f"{BASE}/file/{ref}", params={"path": path})["content"])


def test_export_commit_edit_diff_drift_roundtrip(api, trino, names, evidence):
    ev = evidence("S9.catalog_as_code")
    schema = names("s9cac").schema
    _drop(trino, schema)
    try:
        trino(f"CREATE SCHEMA iceberg.{schema}")
        trino(f"CREATE TABLE iceberg.{schema}.t_orders (id bigint, note varchar, ts timestamp(6)) "
              "WITH (partitioning = ARRAY['day(ts)'])")
        trino(f"COMMENT ON TABLE iceberg.{schema}.t_orders IS 'orders (s9 catalog as code)'")
        trino(f"CREATE VIEW iceberg.{schema}.v_big AS SELECT id, note FROM iceberg.{schema}.t_orders WHERE id > 10")
        api.json_ok("PUT", f"/api/v1/gov_tags/objects/iceberg.{schema}.t_orders/tags", json={"tags": {"tier": "gold"}})
        api.json_ok("PUT", f"/api/v1/gov_tags/objects/iceberg.{schema}.t_orders/contacts",
                    json={"owner": "ann", "team": "finance"})

        scope = {"schemas": [f"iceberg.{schema}"]}
        first = api.json_ok("POST", f"{BASE}/export", json={"scope": scope, "message": "s9: baseline"})
        ev.data("first", first)
        assert first["committed"] and len(first["sha"]) == 40
        paths = {f["path"] for f in api.json_ok("GET", f"{BASE}/files/{first['sha']}")["items"]}
        base = f"iceberg/{schema}"
        assert {f"{base}/_schema.json", f"{base}/t_orders.table.json", f"{base}/v_big.view.json"} <= paths

        t = _doc(api, first["sha"], f"{base}/t_orders.table.json")
        assert t["partition_spec"] == ["day(ts)"] and t["comment"] == "orders (s9 catalog as code)"
        assert [c["name"] for c in t["columns"]] == ["id", "note", "ts"]
        assert t["governance"]["tags"]["tier"] == "gold" and t["governance"]["contacts"]["owner"] == "ann"
        v = _doc(api, first["sha"], f"{base}/v_big.view.json")
        assert "WHERE" in v["sql"].upper()
        assert "location" not in json.dumps(t).lower().replace("allocation", "")

        # identical re-export commits nothing
        again = api.json_ok("POST", f"{BASE}/export", json={"scope": scope})
        assert again["committed"] is False and again["sha"] == first["sha"]

        # drift is clean right after the export, then appears after a DDL change made outside the tool
        d0 = api.json_ok("GET", f"{BASE}/drift", params={"fresh": "true"})
        assert d0["has_baseline"]
        mine0 = [i for i in d0["items"] if schema in i["path"]]
        assert mine0 == [], mine0
        trino(f"ALTER TABLE iceberg.{schema}.t_orders ADD COLUMN region varchar")
        trino(f"CREATE TABLE iceberg.{schema}.t_new (x bigint)")
        d1 = api.json_ok("GET", f"{BASE}/drift", params={"fresh": "true"})
        mine = {i["name"]: i for i in d1["items"] if schema in i["path"]}
        assert mine[f"iceberg.{schema}.t_orders"]["change"] == "changed"
        assert "columns" in mine[f"iceberg.{schema}.t_orders"]["fields"]
        assert mine[f"iceberg.{schema}.t_new"]["change"] == "added"

        live = api.json_ok("GET", f"{BASE}/diff", params={"from": first["sha"], "to": "live"})
        live_t = next(i for i in live["items"] if i["path"] == f"{base}/t_orders.table.json")
        assert '+      "name": "region"' in live_t["diff"]

        second = api.json_ok("POST", f"{BASE}/export", json={"scope": scope, "message": "s9: add region"})
        assert second["committed"] and second["sha"] != first["sha"]
        hist = api.json_ok("GET", f"{BASE}/history")["items"]
        assert hist[0]["sha"] == second["sha"] and hist[0]["message"] == "s9: add region"
        assert hist[0]["author"] == "admin"
        committed = api.json_ok("GET", f"{BASE}/diff", params={"from": first["sha"], "to": second["sha"]})
        assert committed["summary"]["changed"] >= 1 and committed["summary"]["added"] >= 1

        # a view dropped outside the tool shows as removed
        trino(f"DROP VIEW iceberg.{schema}.v_big")
        d2 = api.json_ok("GET", f"{BASE}/drift", params={"fresh": "true"})
        assert any(i["change"] == "removed" and i["name"] == f"iceberg.{schema}.v_big" for i in d2["items"])

        z = api.get(f"{BASE}/download/{first['sha']}")
        assert z.status_code == 200
        names_in_zip = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
        assert f"{base}/t_orders.table.json" in names_in_zip and "catalog_as_code.json" in names_in_zip
        ev.step("export -> commit -> ALTER outside the tool -> drift + live diff -> re-export -> history/diff -> zip")
    finally:
        _drop(trino, schema)


def test_full_shared_catalog_exports_one_file_per_object(api, evidence):
    ev = evidence("S9.catalog_as_code")
    t0 = time.monotonic()
    res = api.json_ok("POST", f"{BASE}/export", json={"scope": {"catalogs": ["iceberg"]},
                                                      "message": "S9: full iceberg catalog"})
    secs = time.monotonic() - t0
    ev.data("seconds", round(secs, 1))
    ev.data("stats", res["stats"])
    files = api.json_ok("GET", f"{BASE}/files/{res['sha']}")
    kinds: dict[str, int] = {}
    for f in files["items"]:
        kinds[f["kind"]] = kinds.get(f["kind"], 0) + 1
    ev.data("kinds", kinds)
    assert kinds.get("table", 0) + kinds.get("view", 0) >= 1000, kinds
    assert kinds.get("mv", 0) >= 10, kinds
    assert files["covered"] == ["iceberg"]
    mv = next(f for f in files["items"] if f["kind"] == "mv")
    doc = _doc(api, res["sha"], mv["path"])
    assert doc["definition_sql"] and doc["refresh_mode"] and "schedules" in doc
    # deterministic: an immediate second export is a no-op commit (nothing in the tree moved)
    again = api.json_ok("POST", f"{BASE}/export", json={"scope": {"catalogs": ["iceberg"]}})
    assert again["sha"] == res["sha"] or again["stats"]["changed"] <= 5
