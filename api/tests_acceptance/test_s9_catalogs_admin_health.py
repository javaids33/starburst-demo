"""S9.catalogs_admin: the catalogs list is joined with federation health (probe, p95, source pull volume)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.acceptance


def test_catalog_health_endpoint(api, evidence):
    r = api.get("/api/v1/catalogs_admin/health")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["minutes"] == 60 and isinstance(body["items"], dict)
    for d in body["items"].values():
        assert "pushdown_suspect" in d
