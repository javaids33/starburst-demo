"""Rollout engine: canary -> promoting -> watching, rollback on breach. State is in Postgres (resumable)."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from ...core.sqlsafe import quote_ident
from ..catalogs_admin.connectors import NAME_RE, REDACTED, TEMPLATES, is_secret_key
from ..catalogs_admin.service import CatalogError

log = logging.getLogger("console.catalog_rollout")

SOURCE = "console-internal"  # probes are Trino Console's own traffic; keep them out of user-facing consumers
ACTOR = "catalog_rollout"
CANARY_SUFFIX = "__canary"
ACTIVE = ("planned", "canary", "promoting", "watching")
DEFAULT_PROBE = "SHOW SCHEMAS FROM {catalog}"
DEFAULT_POLICY: dict[str, Any] = {
    "probe_sql": [],
    "probe_interval_s": 30,
    "watch_minutes": 10,
    "max_error_rate": 0.05,
    "max_p95_wall_ratio": 2.0,
    "min_samples": 5,
}
_LOCK = asyncio.Lock()


class RolloutError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- pure decision


@dataclass(frozen=True)
class Decision:
    breach: bool
    reason: str | None = None


def decide(
    sample: dict[str, Any], baseline: dict[str, Any], policy: dict[str, Any], probes_ok: bool = True
) -> Decision:
    """Pure breach decision. sample/baseline: {queries, rate, p95_wall_s} (USER_ERROR already excluded upstream).

    - a failing probe is always a breach;
    - error rate and p95 are judged only with >= min_samples queries in the sample window;
    - error rate breaches when above max_error_rate AND worse than the baseline (a pre-existing problem is not ours);
    - p95 breaches when above max_p95_wall_ratio x the baseline p95 (needs a baseline p95).
    """
    if not probes_ok:
        return Decision(True, "probe failed")
    queries = int(sample.get("queries") or 0)
    if queries < int(policy.get("min_samples", 5)):
        return Decision(False)
    rate = float(sample.get("rate") or 0.0)
    base_rate = float(baseline.get("rate") or 0.0)
    max_rate = float(policy.get("max_error_rate", 0.05))
    if rate > max_rate and rate > base_rate:
        return Decision(True, f"error rate {rate:.3f} exceeds {max_rate:.3f} (baseline {base_rate:.3f})")
    p95, base_p95 = sample.get("p95_wall_s"), baseline.get("p95_wall_s")
    ratio = float(policy.get("max_p95_wall_ratio", 2.0))
    if p95 is not None and base_p95 and float(base_p95) > 0 and float(p95) > ratio * float(base_p95):
        return Decision(True, f"p95 wall {float(p95):.2f}s exceeds {ratio:g}x baseline {float(base_p95):.2f}s")
    return Decision(False)


# --------------------------------------------------------------------------- helpers


def _now() -> datetime:
    return datetime.now(UTC)


def _secret_keys(connector: str) -> set[str]:
    t = TEMPLATES.get(connector)
    return {f["key"] for f in t[1] if f["secret"]} if t else set()


def _public(run: dict[str, Any]) -> dict[str, Any]:
    out = dict(run)
    out["props"] = {k: (REDACTED if isinstance(v, dict) else v) for k, v in sorted((run.get("props") or {}).items())}
    return out


def _trim(text: str, n: int = 500) -> str:
    return text if len(text) <= n else text[:n] + "..."


class RolloutEngine:
    def __init__(self, ctx: Any):
        self.ctx = ctx
        self.db = ctx.db

    # ---- services (lazy)
    def _admin(self) -> Any:
        svc = self.ctx.registry.service("catalogs_admin")
        if svc is None:
            raise RolloutError(503, "catalogs_admin service unavailable")
        return svc

    def _health(self) -> Any:
        return self.ctx.registry.service("connector_health")

    # ---- reads
    async def active_ids(self) -> list[int]:
        rows = await self.db.fetch(
            "SELECT id FROM catalog_rollout_runs WHERE state = ANY(%s) ORDER BY id", list(ACTIVE))
        return [int(r["id"]) for r in rows]

    async def _row(self, run_id: int) -> dict[str, Any]:
        row = await self.db.fetchrow("SELECT * FROM catalog_rollout_runs WHERE id = %s", run_id)
        if not row:
            raise RolloutError(404, f"rollout {run_id} not found")
        return row

    async def get(self, run_id: int, with_checks: bool = False) -> dict[str, Any]:
        out = _public(await self._row(run_id))
        if with_checks:
            out["checks"] = await self.db.fetch(
                "SELECT ts, phase, probe_sql, ok, wall_ms, error, error_rate, p95_wall_s "
                "FROM catalog_rollout_checks WHERE run_id = %s ORDER BY id", run_id)
        return out

    async def list_runs(self, catalog: str | None, state: str | None, limit: int) -> list[dict[str, Any]]:
        rows = await self.db.fetch(
            "SELECT * FROM catalog_rollout_runs WHERE (%s::text IS NULL OR catalog = %s) "
            "AND (%s::text IS NULL OR state = %s) ORDER BY id DESC LIMIT %s",
            catalog, catalog, state, state, limit)
        return [_public(r) for r in rows]

    # ---- create
    async def create(self, catalog: str, props: dict[str, Any], policy: dict[str, Any], actor: str,
                     note: str | None = None) -> dict[str, Any]:
        if not NAME_RE.match(catalog or "") or CANARY_SUFFIX in catalog:
            raise RolloutError(400, "invalid catalog name")
        admin = self._admin()
        try:
            d = await admin.get_definition(catalog)
        except CatalogError as e:
            raise RolloutError(404 if e.status == 404 else 400, str(e)) from e
        if d.get("desired_state") != "active":
            raise RolloutError(409, f"catalog {catalog!r} is disabled")
        pol = {**DEFAULT_POLICY, **{k: v for k, v in (policy or {}).items() if v is not None}}
        if not pol["probe_sql"]:
            pol["probe_sql"] = [DEFAULT_PROBE]
        try:
            row = await self.db.fetchrow(
                "INSERT INTO catalog_rollout_runs (catalog, connector, from_version, policy, note, requested_by) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                catalog, d["connector"], d["current_version"], Jsonb(pol), note, actor)
        except Exception as e:  # noqa: BLE001 - unique violation: one active rollout per catalog
            if "catalog_rollout_runs_active_uq" in str(e) or "unique" in str(e).lower():
                raise RolloutError(409, f"catalog {catalog!r} already has an active rollout") from e
            raise
        run_id = int(row["id"])  # type: ignore[index]
        stored = await self._store_props(run_id, d["connector"], props or {})
        await self.db.execute("UPDATE catalog_rollout_runs SET props = %s WHERE id = %s", Jsonb(stored), run_id)
        return await self.get(run_id)

    async def _store_props(self, run_id: int, connector: str, incoming: dict[str, Any]) -> dict[str, Any]:
        """Secrets are encrypted by catalogs_admin and kept as {"$secret_ref": ref}; omitted ones keep their value."""
        admin = self._admin()
        secret_keys = _secret_keys(connector)
        out: dict[str, Any] = {}
        for k, v in incoming.items():
            if v is None:
                continue
            if isinstance(v, dict):
                if "$secret_ref" not in v:
                    raise RolloutError(400, f"property {k!r} must be a scalar or a $secret_ref")
                out[k] = {"$secret_ref": v["$secret_ref"]}
            elif is_secret_key(k) or k in secret_keys:
                if v == REDACTED or v == "":
                    continue
                ref = f"catalog_rollout.{run_id}.{k}"
                await admin.store_secret(ref, str(v))
                out[k] = {"$secret_ref": ref}
            elif isinstance(v, list):
                raise RolloutError(400, f"property {k!r} must be a scalar")
            else:
                out[k] = v
        return out

    # ---- abort / rollback (API)
    async def abort(self, run_id: int, actor: str) -> dict[str, Any]:
        async with _LOCK:
            run = await self._row(run_id)
            if run["state"] in ("planned", "canary"):
                await self._drop_canary(run["catalog"])
            elif run["state"] != "watching":
                raise RolloutError(409, f"cannot abort a rollout in state {run['state']!r}")
            await self._finish(run_id, "aborted", f"aborted by {actor}", from_states=ACTIVE)
        return await self.get(run_id, with_checks=True)

    async def manual_rollback(self, run_id: int, actor: str) -> dict[str, Any]:
        async with _LOCK:
            run = await self._row(run_id)
            if run["state"] not in ("watching", "succeeded"):
                raise RolloutError(409, f"cannot roll back a rollout in state {run['state']!r}")
            await self._rollback(run, f"manual rollback by {actor}", actor=actor, open_incident=False)
        return await self.get(run_id, with_checks=True)

    # ---- state transitions
    async def _finish(
        self, run_id: int, state: str, reason: str | None, from_states: tuple[str, ...] | list[str]
    ) -> bool:
        n = await self.db.execute(
            "UPDATE catalog_rollout_runs SET state = %s, reason = %s, finished_at = %s "
            "WHERE id = %s AND state = ANY(%s)", state, reason, _now(), run_id, list(from_states))
        return bool(n)

    async def _set_state(self, run_id: int, state: str, now: datetime, **extra: Any) -> None:
        sets = ["state = %s", "phase_started_at = %s"]
        args: list[Any] = [state, now]
        for k, v in extra.items():
            sets.append(f"{k} = %s")
            args.append(v)
        args.append(run_id)
        await self.db.execute(f"UPDATE catalog_rollout_runs SET {', '.join(sets)} WHERE id = %s", *args)  # noqa: S608

    async def _drop_canary(self, catalog: str) -> None:
        name = catalog + CANARY_SUFFIX
        try:
            await self._admin().delete(name, name, ACTOR)
        except CatalogError as e:
            if e.status != 404:
                log.warning("dropping canary %s failed: %s", name, e)

    async def _probe(self, run_id: int, phase: str, catalog: str, sqls: list[str], now: datetime,
                     error_rate: float | None = None, p95: float | None = None) -> bool:
        all_ok = True
        for tpl in sqls:
            sql = tpl.replace("{catalog}", quote_ident(catalog))
            t0 = time.monotonic()
            err: str | None = None
            try:
                res = await self.ctx.trino.execute(sql, source=SOURCE)
                if res.error:
                    err = res.error.message
            except Exception as e:  # noqa: BLE001
                err = str(e)
            ok = err is None
            all_ok = all_ok and ok
            await self.db.execute(
                "INSERT INTO catalog_rollout_checks "
                "(run_id, ts, phase, probe_sql, ok, wall_ms, error, error_rate, p95_wall_s) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                run_id, now, phase, tpl, ok, int((time.monotonic() - t0) * 1000), _trim(err) if err else None,
                error_rate, p95)
        return all_ok

    async def _rollback(self, run: dict[str, Any], reason: str, actor: str = ACTOR, open_incident: bool = True) -> None:
        catalog = run["catalog"]
        try:
            await self._admin().rollback(catalog, int(run["from_version"]), actor)
        except CatalogError as e:
            await self._finish(run["id"], "failed", _trim(f"{reason}; rollback to v{run['from_version']} failed: {e}"),
                               from_states=("watching", "promoting", "succeeded"))
            await self._open_incident(run, f"catalog rollout failed and rollback failed: {e}")
            return
        await self._finish(run["id"], "rolled_back", _trim(reason), from_states=("watching", "promoting", "succeeded"))
        if open_incident:
            await self._open_incident(run, reason)

    async def _open_incident(self, run: dict[str, Any], reason: str) -> None:
        inc = self.ctx.registry.service("incidents")
        if inc is None:
            return
        try:
            await inc.open(
                kind="run_failed", title="catalog rollout rolled back", severity="critical", fqn=run["catalog"],
                detail={"rollout_id": run["id"], "from_version": run["from_version"],
                        "to_version": run.get("to_version"), "reason": _trim(reason)},
                dedup_key=f"catalog_rollout:{run['id']}", source_feature="catalog_rollout")
        except Exception:
            log.exception("opening incident for rollout %s failed", run["id"])

    # ---- the step function (idempotent; resumes from persisted state)
    async def step(self, run_id: int, now: datetime | None = None) -> str:
        async with _LOCK:
            now = now or _now()
            run = await self._row(run_id)
            if run["state"] == "planned":
                await self._set_state(run_id, "canary", now)
                run = await self._row(run_id)
            if run["state"] == "canary":
                await self._canary(run, now)
                run = await self._row(run_id)
            if run["state"] == "promoting":
                await self._promote(run, now)
                run = await self._row(run_id)
            elif run["state"] == "watching":
                await self._watch(run, now)
                run = await self._row(run_id)
            return run["state"]

    async def _canary(self, run: dict[str, Any], now: datetime) -> None:
        rid, catalog = run["id"], run["catalog"]
        canary = catalog + CANARY_SUFFIX
        admin = self._admin()
        await self._drop_canary(catalog)  # leftover from an interrupted attempt
        try:
            cur = await admin.get_definition(catalog, redacted=False)
            if cur["current_version"] != run["from_version"]:
                raise CatalogError(409, f"catalog moved from v{run['from_version']} to v{cur['current_version']}")
            props = {**cur["properties"], **run["props"]}
            await admin.create(canary, cur["connector"], props, ACTOR, note=f"canary for rollout {rid}")
        except CatalogError as e:
            await self._finish(rid, "failed", _trim(f"canary create failed: {e}"), from_states=("canary",))
            return
        ok = await self._probe(rid, "canary", canary, run["policy"]["probe_sql"], now)
        if not ok:
            await self._drop_canary(catalog)
            await self._finish(rid, "failed", "canary probes failed; live catalog untouched", from_states=("canary",))
            return
        await self._set_state(rid, "promoting", now)

    async def _promote(self, run: dict[str, Any], now: datetime) -> None:
        rid, catalog = run["id"], run["catalog"]
        admin = self._admin()
        try:
            cur = await admin.get_definition(catalog)
            if run["to_version"] is None and cur["current_version"] == run["from_version"]:
                # update() replaces the whole non-secret set: send live props (secrets redacted = kept) + the delta
                merged = {**cur["properties"], **run["props"]}
                cur = await admin.update(catalog, merged, ACTOR, note=f"rollout {rid}")
            to_version = cur["current_version"]
        except CatalogError as e:
            await self._drop_canary(catalog)
            await self._finish(rid, "failed", _trim(f"promotion failed (previous version restored): {e}"),
                               from_states=("promoting",))
            return
        await self.db.execute("UPDATE catalog_rollout_runs SET to_version = %s WHERE id = %s", to_version, rid)
        run = {**run, "to_version": to_version}
        await self._drop_canary(catalog)
        if not await self._probe(rid, "promoting", catalog, run["policy"]["probe_sql"], now):
            await self._rollback(run, "probes failed after promotion")
            return
        await self._set_state(rid, "watching", now, last_check_at=now)

    async def _watch(self, run: dict[str, Any], now: datetime) -> None:
        rid, catalog, pol = run["id"], run["catalog"], run["policy"]
        last = run["last_check_at"]
        if last is not None and (now - last).total_seconds() < float(pol["probe_interval_s"]):
            return
        start = run["phase_started_at"]
        elapsed = max(now - start, timedelta(0))
        health = self._health()
        sample: dict[str, Any] = {}
        base: dict[str, Any] = {}
        if health is not None:
            sample = await health.error_rate(catalog, start, now)
            # Stats are per-minute buckets and the sample window includes the promotion minute's bucket,
            # so the baseline must end at the start of that minute or the two windows overlap.
            base_end = start.replace(second=0, microsecond=0)
            base = await health.error_rate(catalog, base_end - max(elapsed, timedelta(minutes=1)), base_end)
        probes_ok = await self._probe(
            rid, "watching", catalog, pol["probe_sql"], now, sample.get("rate"), sample.get("p95_wall_s"))
        await self.db.execute("UPDATE catalog_rollout_runs SET last_check_at = %s WHERE id = %s", now, rid)
        d = decide(sample, base, pol, probes_ok)
        if d.breach:
            await self._rollback(run, d.reason or "breach")
        elif elapsed >= timedelta(minutes=float(pol["watch_minutes"])):
            await self._finish(rid, "succeeded", None, from_states=("watching",))
