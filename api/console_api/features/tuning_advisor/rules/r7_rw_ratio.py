"""R7 read/write ratio per catalog: write-dominated -> writer tuning; extremely read-heavy -> caching / precompute."""

from __future__ import annotations

from typing import Any

from . import Finding, Window, change

RULE_ID = "R7"
GB = 1024**3
MIN_QUERIES = 5
MIN_BYTES = 1 * GB
WRITE_HEAVY_RATIO = 0.5  # read bytes / written bytes below this
READ_HEAVY_RATIO = 1000.0  # read bytes / written bytes above this (or no writes at all)

READ_SQL = """
SELECT c AS catalog, count(*)::int AS n, COALESCE(sum(physical_input_bytes), 0)::bigint AS read_bytes
  FROM query_events_completed, unnest(catalogs) AS c
 WHERE NOT internal AND state = 'FINISHED' AND end_time > now() - make_interval(secs => %s)
 GROUP BY c
"""
WRITE_SQL = """
SELECT split_part(output_table, '.', 1) AS catalog, count(*)::int AS n,
       COALESCE(sum(written_bytes), 0)::bigint AS written_bytes
  FROM query_events_completed
 WHERE NOT internal AND state = 'FINISHED' AND output_table IS NOT NULL AND written_bytes > 0
   AND end_time > now() - make_interval(secs => %s)
 GROUP BY 1
"""
SAMPLE_SQL = """
SELECT query_id, physical_input_bytes, written_bytes FROM query_events_completed
 WHERE NOT internal AND state = 'FINISHED' AND (%s = ANY(catalogs) OR split_part(output_table, '.', 1) = %s)
   AND end_time > now() - make_interval(secs => %s)
 ORDER BY COALESCE(physical_input_bytes, 0) + COALESCE(written_bytes, 0) DESC LIMIT 5
"""


async def evaluate(ctx: Any, window: Window) -> list[Finding]:
    out: list[Finding] = []
    reads = {r["catalog"]: r for r in await ctx.db.fetch(READ_SQL, window.seconds)}
    writes = {r["catalog"]: r for r in await ctx.db.fetch(WRITE_SQL, window.seconds)}
    for cat in sorted(set(reads) | set(writes)):
        rb = int(reads.get(cat, {}).get("read_bytes") or 0)
        wb = int(writes.get(cat, {}).get("written_bytes") or 0)
        n = int(reads.get(cat, {}).get("n") or 0) + int(writes.get(cat, {}).get("n") or 0)
        if not cat or n < MIN_QUERIES:
            continue
        ratio = rb / wb if wb else None
        if wb >= MIN_BYTES and ratio is not None and ratio < WRITE_HEAVY_RATIO:
            title = f"Catalog {cat} is write-dominated ({wb / GB:.1f}GB written vs {rb / GB:.1f}GB read)"
            rec = (
                "Write-heavy workload: let writers scale (scale_writers / task_scale_writers_enabled), set "
                "target_max_file_size so each writer emits large files, and schedule EXECUTE optimize after "
                "ingest rather than on the read path."
            )
            chg = change("session_property", "scale_writers", None, "true", "SET SESSION scale_writers = true")
        elif rb >= MIN_BYTES and (wb == 0 or (ratio is not None and ratio > READ_HEAVY_RATIO)):
            title = f"Catalog {cat} is read-dominated ({rb / GB:.1f}GB read, {wb / GB:.2f}GB written)"
            rec = (
                "Read-heavy workload: enable the Trino filesystem cache (fs.cache.enabled=true and "
                "fs.cache.directories in the catalog properties), keep files compacted, and consider "
                "materialized views or pre-aggregated tables for repeated scans. JVM sizing advice only: give "
                "workers enough heap headroom for the cache's metadata; no automatic change is proposed."
            )
            chg = change("catalog_property", "fs.cache.enabled", "false", "true")
        else:
            continue
        samples = await ctx.db.fetch(SAMPLE_SQL, cat, cat, window.seconds)
        out.append(
            Finding(
                rule_id=RULE_ID, severity="info", scope_type="catalog", scope_name=cat,
                title=title, recommendation=rec,
                evidence=[
                    {"query_id": s["query_id"], "physical_input_bytes": s["physical_input_bytes"],
                     "written_bytes": s["written_bytes"], "read_bytes_total": rb, "written_bytes_total": wb}
                    for s in samples
                ],
                suggested_change=chg,
            )
        )
    return out
