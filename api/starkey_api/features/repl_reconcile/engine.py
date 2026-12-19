"""Reconciliation engine: SQL builders (pure) and the counts / keys runs."""

from __future__ import annotations

import json
from typing import Any

from ...core.sqlsafe import qualified, quote_ident, sql_literal, validate_ident
from ...core.tags import source_for, starkey_tags

FEATURE_ID = "repl_reconcile"
SOURCE = source_for(FEATURE_ID)
MODES = ("counts", "keys")
BUCKETS = 256
DELETE_BATCH = 1000
SAMPLE_LIMIT = 100
TIMEOUT_S = 600.0


class ReconcileError(Exception):
    pass


class JobNotFound(ReconcileError):
    pass


# ---------------------------------------------------------------- pure SQL builders


def src_ref(job: dict[str, Any]) -> str:
    return qualified(job["source_catalog"], job["src_schema"], job["src_table"])


def target_ref(job: dict[str, Any]) -> str:
    return qualified(job["target_catalog"] or "iceberg", job["target_schema"], job["target_table"])


def pk_columns(job: dict[str, Any]) -> list[str]:
    pks = [validate_ident(str(c)) for c in (job.get("pk_columns") or [])]
    return pks


def row_key_expr(pks: list[str]) -> str:
    """concat_ws('|', coalesce(CAST(pk AS varchar), '\\N'), ...): NULL never collapses a component."""
    parts = ", ".join(f"coalesce(CAST({quote_ident(p)} AS varchar), '\\N')" for p in pks)
    return f"concat_ws('|', {parts})"


def hash_expr(pks: list[str]) -> str:
    return f"from_big_endian_64(xxhash64(to_utf8({row_key_expr(pks)})))"


def count_sql(ref: str, cursor: str | None) -> str:
    cur = f", CAST(max({quote_ident(cursor)}) AS varchar)" if cursor else ""
    return f"SELECT count(*){cur} FROM {ref}"


def bucket_sql(ref: str, pks: list[str]) -> str:
    return (
        f"SELECT bitwise_and(h, {BUCKETS - 1}) AS b, count(*) AS c, bitwise_xor_agg(h) AS x "
        f"FROM (SELECT {hash_expr(pks)} AS h FROM {ref}) GROUP BY 1"
    )


def keys_sql(ref: str, pks: list[str], buckets: list[int]) -> str:
    ids = ", ".join(str(int(b)) for b in sorted(buckets))
    return (
        f"SELECT k FROM (SELECT {row_key_expr(pks)} AS k, {hash_expr(pks)} AS h FROM {ref}) "
        f"WHERE bitwise_and(h, {BUCKETS - 1}) IN ({ids})"
    )


def delete_sql(ref: str, pks: list[str], keys: list[str]) -> str:
    lits = ", ".join(sql_literal(k) for k in keys)
    return f"DELETE FROM {ref} WHERE {row_key_expr(pks)} IN ({lits})"


def diff_buckets(src: dict[int, tuple[int, int]], tgt: dict[int, tuple[int, int]]) -> list[int]:
    return sorted(b for b in set(src) | set(tgt) if src.get(b, (0, 0)) != tgt.get(b, (0, 0)))


# ---------------------------------------------------------------- runner


class Reconciler:
    def __init__(self, ctx: Any, job: dict[str, Any], run_as: str | None, run_key: str) -> None:
        self.ctx = ctx
        self.job = job
        self.run_as = run_as
        self.tags = starkey_tags(FEATURE_ID, job=job["id"], run=run_key)

    async def sql(self, sql: str) -> list[list[Any]]:
        res = await self.ctx.trino.execute(sql, user=self.run_as, source=SOURCE, client_tags=self.tags,
                                           timeout_s=TIMEOUT_S)
        if res.error:
            raise ReconcileError(res.error.message)
        return res.rows

    async def pushed_down(self, ref: str, pks: list[str]) -> bool:
        """True when the source-side hash expression is evaluated inside the connector (not seen in the plan)."""
        try:
            rows = await self.sql("EXPLAIN " + bucket_sql(ref, pks))
        except ReconcileError:
            return False
        plan = "\n".join(str(r[0]) for r in rows)
        return "xxhash64" not in plan

    async def counts(self) -> dict[str, Any]:
        cur = self.job.get("cursor_column")
        s = (await self.sql(count_sql(src_ref(self.job), cur)))[0]
        t = (await self.sql(count_sql(target_ref(self.job), cur)))[0]
        sc, tc = int(s[0]), int(t[0])
        return {
            "source_count": sc, "target_count": tc,
            "missing_in_target": max(0, sc - tc), "extra_in_target": max(0, tc - sc),
            "extra_keys_sample": [], "extra_keys": [], "applied": False, "source_pushdown": None,
            "max_cursor_source": s[1] if cur else None, "max_cursor_target": t[1] if cur else None,
        }

    async def _buckets(self, ref: str, pks: list[str]) -> dict[int, tuple[int, int]]:
        return {int(b): (int(c), int(x)) for b, c, x in await self.sql(bucket_sql(ref, pks))}

    async def keys(self, apply_deletes: bool) -> dict[str, Any]:
        pks = pk_columns(self.job)
        if not pks:
            raise ReconcileError("keys mode requires pk_columns on the job")
        sref, tref = src_ref(self.job), target_ref(self.job)
        pushed = await self.pushed_down(sref, pks)
        sb, tb = await self._buckets(sref, pks), await self._buckets(tref, pks)
        diff = diff_buckets(sb, tb)
        missing: set[str] = set()
        extra: set[str] = set()
        if diff:
            sk = {str(r[0]) for r in await self.sql(keys_sql(sref, pks, diff))}
            tk = {str(r[0]) for r in await self.sql(keys_sql(tref, pks, diff))}
            missing, extra = sk - tk, tk - sk
        applied = False
        extra_sorted = sorted(extra)
        if apply_deletes and extra_sorted:
            for i in range(0, len(extra_sorted), DELETE_BATCH):
                await self.sql(delete_sql(tref, pks, extra_sorted[i:i + DELETE_BATCH]))
            applied = True
        return {
            "source_count": sum(c for c, _ in sb.values()), "target_count": sum(c for c, _ in tb.values()),
            "missing_in_target": len(missing), "extra_in_target": len(extra),
            "extra_keys_sample": extra_sorted[:SAMPLE_LIMIT], "extra_keys": extra_sorted,
            "applied": applied, "source_pushdown": pushed, "max_cursor_source": None, "max_cursor_target": None,
        }


async def reconcile(ctx: Any, job: dict[str, Any], mode: str, apply_deletes: bool = False,
                    run_as: str | None = None) -> dict[str, Any]:
    """Run one reconciliation, persist it (errors included) and return the stored row."""
    if mode not in MODES:
        raise ReconcileError(f"mode must be one of {list(MODES)}")
    if apply_deletes and mode != "keys":
        raise ReconcileError("apply_deletes requires mode=keys")
    rec = Reconciler(ctx, job, run_as, f"{job['id']}-{mode}")
    error: str | None = None
    try:
        out = await (rec.keys(apply_deletes) if mode == "keys" else rec.counts())
    except ReconcileError as e:
        error, out = str(e), {}
    except ValueError as e:  # invalid identifier from the job
        error, out = str(e), {}
    row = await ctx.db.fetchrow(
        "INSERT INTO repl_reconcile_runs (job_id, mode, source_count, target_count, missing_in_target, "
        "extra_in_target, extra_keys_sample, applied, source_pushdown, max_cursor_source, max_cursor_target, error) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s) RETURNING *",
        job["id"], mode, out.get("source_count"), out.get("target_count"), out.get("missing_in_target"),
        out.get("extra_in_target"), json.dumps(out.get("extra_keys_sample", [])), bool(out.get("applied")),
        out.get("source_pushdown"), out.get("max_cursor_source"), out.get("max_cursor_target"), error)
    return row or {}


async def get_job(ctx: Any, job_id: int) -> dict[str, Any]:
    svc = ctx.registry.service("repl_jobs")
    if svc is None:
        raise ReconcileError("repl_jobs service unavailable")
    job = await svc.get(job_id)
    if job is None:
        raise JobNotFound(job_id)
    return job
