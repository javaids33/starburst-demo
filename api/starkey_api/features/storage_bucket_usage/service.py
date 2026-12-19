"""Bucket listing, location mapping, storage and read queries for storage_bucket_usage.

Objects are listed with boto3 list_objects_v2 (endpoint STARKEY_S3_ENDPOINT, AWS_* env credentials) and mapped to
Iceberg tables by the table LOCATION from storage_growth_latest. REST-catalog tables live under
<schema>/<table>-<uuid>, so the mapping is by longest matching location prefix, never by a fixed prefix depth.
Objects under no known location are aggregated per top two directories as unmapped (possible orphan) rows.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from starkey_api.core.sqlsafe import fqn as make_fqn

FEATURE_ID = "storage_bucket_usage"
MAX_OBJECTS = 1_000_000  # per bucket; beyond this the bucket's rows are flagged truncated
RETENTION_DAYS = 90
DEFAULT_SAMPLE_HOURS = 24.0
UNMAPPED_DEPTH = 2
RETENTION_THRESHOLD = "7d"


class SampleError(Exception):
    """Listing failed for a bucket; other buckets still run."""


def sample_interval_s() -> float:
    try:
        hours = float(os.environ.get("STARKEY_BUCKET_SAMPLE_HOURS", DEFAULT_SAMPLE_HOURS))
    except ValueError:
        hours = DEFAULT_SAMPLE_HOURS
    return max(hours, 0.01) * 3600.0


def make_s3_client(settings: Any) -> Any:
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        region_name=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1",
        config=Config(s3={"addressing_style": "path"}),
    )


def parse_location(location: str | None) -> tuple[str, str] | None:
    """s3://bucket/a/b -> ('bucket', 'a/b/'); the key prefix always ends with '/' ('' for the bucket root)."""
    if not location:
        return None
    u = urlparse(location.strip())
    if u.scheme not in ("s3", "s3a", "s3n") or not u.netloc:
        return None
    key = u.path.strip("/")
    return u.netloc, (key + "/") if key else ""


LocationIndex = dict[str, dict[str, str]]  # bucket -> {key prefix -> fqn}


def build_index(rows: Iterable[dict[str, Any]]) -> LocationIndex:
    index: LocationIndex = {}
    for r in rows:
        parsed = parse_location(r.get("location"))
        if parsed is None:
            continue
        bucket, prefix = parsed
        index.setdefault(bucket, {})[prefix] = make_fqn(r["catalog"], r["schema_name"], r["table_name"])
    return index


def map_key(key: str, locs: dict[str, str]) -> tuple[str, str | None]:
    """(prefix, fqn) the object counts under: the deepest known location containing it, else an unmapped dir."""
    parts = key.split("/")[:-1]
    for depth in range(len(parts), 0, -1):
        p = "/".join(parts[:depth]) + "/"
        if p in locs:
            return p, locs[p]
    if "" in locs:
        return "", locs[""]
    return ("/".join(parts[:UNMAPPED_DEPTH]) + "/") if parts else "", None


def scan_bucket(client: Any, bucket: str, locs: dict[str, str], cap: int | None = None) -> dict[str, Any]:
    """List one bucket (blocking). Returns {rows: {prefix: [fqn, count, bytes]}, objects, truncated}."""
    cap = MAX_OBJECTS if cap is None else cap
    rows: dict[str, list[Any]] = {}
    seen = 0
    truncated = False
    token: str | None = None
    while not truncated:
        kw: dict[str, Any] = {"Bucket": bucket}
        if token:
            kw["ContinuationToken"] = token
        page = client.list_objects_v2(**kw)
        for obj in page.get("Contents") or []:
            if seen >= cap:
                truncated = True
                break
            prefix, f = map_key(obj["Key"], locs)
            row = rows.setdefault(prefix, [f, 0, 0])
            row[1] += 1
            row[2] += int(obj.get("Size") or 0)
            seen += 1
        if not page.get("IsTruncated") or not page.get("NextContinuationToken"):
            break
        token = page["NextContinuationToken"]
    return {"rows": rows, "objects": seen, "truncated": truncated}


async def known_locations(db: Any) -> list[dict[str, Any]]:
    return await db.fetch(
        "SELECT catalog, schema_name, table_name, total_bytes, location FROM storage_growth_latest "
        "WHERE location IS NOT NULL"
    )


def bucket_names(index: LocationIndex) -> list[str]:
    extra = [b.strip() for b in os.environ.get("STARKEY_S3_BUCKETS", "").split(",") if b.strip()]
    return sorted(set(index) | set(extra))


async def sample_all(ctx: Any, now: datetime | None = None) -> dict[str, Any]:
    """Scan every known bucket once and store the per-prefix rows. Per-bucket failures do not abort the run."""
    now = now or datetime.now(UTC)
    try:
        client = make_s3_client(ctx.settings)
        index = build_index(await known_locations(ctx.db))
        names = bucket_names(index)
        if not names:
            names = sorted(b["Name"] for b in (await asyncio.to_thread(client.list_buckets)).get("Buckets", []))
    except Exception as e:
        return {"sampled_at": now.isoformat(), "buckets": [], "stored": 0, "failed": [], "error": str(e)}
    out: list[tuple[Any, ...]] = []
    scanned: list[dict[str, Any]] = []
    failed: list[str] = []
    for bucket in names:
        try:
            res = await asyncio.to_thread(scan_bucket, client, bucket, index.get(bucket, {}))
        except Exception as e:
            ctx.log.warning("bucket %s listing failed: %s", bucket, e)
            failed.append(bucket)
            continue
        for prefix, (f, count, size) in res["rows"].items():
            out.append((now, bucket, prefix, f, count, size, res["truncated"]))
        scanned.append({"bucket": bucket, "objects": res["objects"], "truncated": res["truncated"]})
    if out:
        await store_rows(ctx.db, out)
    return {"sampled_at": now.isoformat(), "buckets": scanned, "stored": len(out), "failed": failed, "error": None}


async def store_rows(db: Any, rows: list[tuple[Any, ...]]) -> None:
    await db.executemany(
        "INSERT INTO storage_bucket_usage_samples "
        "(sampled_at, bucket, prefix, fqn, object_count, total_bytes, truncated) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        rows,
    )


async def prune(db: Any, retention_days: int = RETENTION_DAYS) -> int:
    return await db.execute(
        "DELETE FROM storage_bucket_usage_samples WHERE sampled_at < now() - (%s::int * interval '1 day')",
        retention_days,
    )


# ---------------------------------------------------------------- reads


def _int(v: Any) -> int:
    return int(v) if v is not None else 0


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


async def series(db: Any, bucket: str, prefix: str | None, days: int) -> list[dict[str, Any]]:
    """Per-sample totals for a bucket, or for every prefix starting with `prefix`."""
    where = ["bucket = %s", "sampled_at >= now() - (%s::int * interval '1 day')"]
    args: list[Any] = [bucket, days]
    if prefix:
        where.append("starts_with(prefix, %s)")
        args.append(prefix)
    rows = await db.fetch(
        "SELECT sampled_at, sum(object_count)::bigint AS object_count, sum(total_bytes)::bigint AS total_bytes, "
        "bool_or(truncated) AS truncated, count(*)::int AS prefixes "
        f"FROM storage_bucket_usage_samples WHERE {' AND '.join(where)} GROUP BY sampled_at ORDER BY sampled_at",
        *args,
    )
    return [
        {
            "sampled_at": _iso(r["sampled_at"]),
            "object_count": _int(r["object_count"]),
            "total_bytes": _int(r["total_bytes"]),
            "truncated": bool(r["truncated"]),
            "prefixes": _int(r["prefixes"]),
        }
        for r in rows
    ]


async def buckets(db: Any) -> list[dict[str, Any]]:
    rows = await db.fetch(
        "SELECT s.bucket, s.sampled_at, sum(s.object_count)::bigint AS object_count, "
        "sum(s.total_bytes)::bigint AS total_bytes, bool_or(s.truncated) AS truncated "
        "FROM storage_bucket_usage_samples s "
        "WHERE s.sampled_at = (SELECT max(sampled_at) FROM storage_bucket_usage_samples) "
        "GROUP BY s.bucket, s.sampled_at ORDER BY s.bucket"
    )
    return [
        {
            "bucket": r["bucket"],
            "sampled_at": _iso(r["sampled_at"]),
            "object_count": _int(r["object_count"]),
            "total_bytes": _int(r["total_bytes"]),
            "truncated": bool(r["truncated"]),
        }
        for r in rows
    ]


def remove_orphans_sql(fqn: str) -> str:
    return f"ALTER TABLE {fqn} EXECUTE remove_orphan_files(retention_threshold => '{RETENTION_THRESHOLD}')"


def orphan_items(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Candidates from the latest sample. Mapped: bytes under location minus live table bytes (zero or negative
    differences are dropped). Unmapped prefixes are candidates in full. SQL is generated only, never executed."""
    items: list[dict[str, Any]] = []
    for r in rows:
        under = _int(r["total_bytes"])
        f = r.get("fqn")
        if f is None:
            if under <= 0:
                continue
            items.append({
                "bucket": r["bucket"], "prefix": r["prefix"], "fqn": None, "kind": "unmapped",
                "object_count": _int(r["object_count"]), "bytes_under_location": under, "table_bytes": None,
                "orphan_bytes": under, "truncated": bool(r["truncated"]), "sql": None,
                "sampled_at": _iso(r["sampled_at"]),
            })
            continue
        live = _int(r.get("live_bytes"))
        diff = under - live
        if diff <= 0:
            continue
        items.append({
            "bucket": r["bucket"], "prefix": r["prefix"], "fqn": f, "kind": "table",
            "object_count": _int(r["object_count"]), "bytes_under_location": under, "table_bytes": live,
            "orphan_bytes": diff, "truncated": bool(r["truncated"]), "sql": remove_orphans_sql(f),
            "sampled_at": _iso(r["sampled_at"]),
        })
    items.sort(key=lambda i: i["orphan_bytes"], reverse=True)
    return items


async def orphans(db: Any) -> list[dict[str, Any]]:
    rows = await db.fetch(
        "SELECT s.bucket, s.prefix, s.fqn, s.object_count, s.total_bytes, s.truncated, s.sampled_at, "
        "l.total_bytes AS live_bytes FROM storage_bucket_usage_samples s "
        "LEFT JOIN storage_growth_latest l "
        "ON lower(l.catalog || '.' || l.schema_name || '.' || l.table_name) = s.fqn "
        "WHERE s.sampled_at = (SELECT max(sampled_at) FROM storage_bucket_usage_samples)"
    )
    return orphan_items(rows)
