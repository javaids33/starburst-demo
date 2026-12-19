# ruff: noqa: E501
import json

import pytest

from console_api.features.releases import catalog, planner, versions
from console_api.testing.db import make_ctx


class FakeCac:
    TREE = {
        "iceberg/sales/orders.table.json": {"columns": [{"name": "ID", "type": "bigint"}, {"name": "amt", "type": "double"}]},
        "iceberg/sales/v.view.json": {"sql": "SELECT id FROM orders"},
        "iceberg/sales/m.mv.json": {"definition_sql": "SELECT 1"},
        "iceberg/sales/_schema.json": {},
        "other/x/t.table.json": {"columns": []},
    }

    async def files(self, ref):
        if ref == "nope":
            raise LookupError("no such ref")
        items = []
        for p in self.TREE:
            parts = p.split("/")
            leaf = parts[-1]
            if leaf.startswith("_"):
                items.append({"path": p, "name": ".".join(parts[:2]), "kind": "schema"})
            else:
                stem, kind, _ = leaf.rsplit(".", 2)
                items.append({"path": p, "name": f"{parts[0]}.{parts[1]}.{stem}", "kind": kind})
        return {"items": items}

    async def file_content(self, ref, path):
        return json.dumps(self.TREE[path])


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(versions, "_service_module", lambda: FakeCac())


async def test_load_version_reads_tables_and_views_only(fake):
    cat = await versions.load_version(None, "abc", "iceberg")
    assert cat.name == "iceberg"
    assert cat.schemas["sales"].tables["orders"] == [("id", "bigint"), ("amt", "double")]
    assert cat.schemas["sales"].views == {"v": "SELECT id FROM orders"}
    assert cat.schemas["sales"].mvs == {}  # managed MVs are not release DDL


async def test_version_is_ambiguous_without_a_catalog(fake):
    with pytest.raises(ValueError, match="covers catalogs"):
        await versions.load_version(None, "abc", None)


async def test_diff_between_two_versions_builds_ddl(fake):
    ctx = make_ctx()
    older = await planner._resolve_ref(ctx, {"version": "abc"}, "iceberg")
    newer = catalog.normalize({"catalog": "iceberg", "schemas": {"sales": {"tables": {"orders": {"columns": [
        {"name": "id", "type": "bigint"}, {"name": "amt", "type": "double"}, {"name": "note", "type": "varchar"}]}}}}})
    assert catalog.diff(older, newer) == ['ALTER TABLE "iceberg"."sales"."orders" ADD COLUMN "note" varchar']
    with pytest.raises(planner.PlanError, match="not found"):
        await planner._resolve_ref(ctx, {"version": "nope"}, "iceberg")
