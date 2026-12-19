"""Live check against the shared MinIO: warehouse bytes within 1% of `mc du`, and iceberg.demo.t mapped by location.

Needs the stack (MinIO :9000, Postgres) and docker for `mc du`; run with -m integration.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess

import pytest

from console_api.core.settings import Settings
from console_api.features.storage_bucket_usage.service import build_index, make_s3_client, scan_bucket

pytestmark = pytest.mark.integration

ENDPOINT = os.environ.get("CONSOLE_TEST_S3_ENDPOINT", "http://localhost:9000")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", os.environ.get("AWS_ACCESS_KEY_ID", "admin"))
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", os.environ.get("AWS_SECRET_ACCESS_KEY", "password"))
    return make_s3_client(Settings(s3_endpoint=ENDPOINT))


def _mc_du(bucket: str) -> int | None:
    if shutil.which("docker") is None:
        return None
    script = (
        f"mc alias set l http://host.docker.internal:9000 admin password >/dev/null && mc du --json l/{bucket}"
    )
    p = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "sh", "minio/mc", "-c", script],
        capture_output=True, text=True, timeout=120,
    )
    m = re.search(r'"size":\s*(\d+)', p.stdout)
    return int(m.group(1)) if m else None


def test_warehouse_bytes_within_one_percent_of_mc_du(client):
    res = scan_bucket(client, "warehouse", {})
    total = sum(r[2] for r in res["rows"].values())
    mc = _mc_du("warehouse")
    if mc is None:
        pytest.skip("mc du unavailable")
    assert abs(total - mc) <= max(mc * 0.01, 1)


def test_iceberg_demo_t_is_mapped_by_location(client):
    import psycopg

    url = os.environ.get("CONSOLE_TEST_DATABASE_URL", "postgresql://console:console@localhost:5433/console")
    with psycopg.connect(url) as conn:
        cur = conn.execute(
            "SELECT catalog, schema_name, table_name, location FROM console.storage_growth_latest "
            "WHERE catalog = 'iceberg' AND schema_name = 'demo' AND table_name = 't'"
        )
        rows = [dict(zip(("catalog", "schema_name", "table_name", "location"), r, strict=True)) for r in cur.fetchall()]
    if not rows:
        pytest.skip("iceberg.demo.t has no storage_growth sample")
    index = build_index(rows)
    bucket = next(iter(index))
    res = scan_bucket(client, bucket, index[bucket])
    mapped = [f for f, _, _ in res["rows"].values() if f == "iceberg.demo.t"]
    assert mapped, "no objects mapped to iceberg.demo.t"
