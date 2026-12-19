"""Turn a personal query fingerprint into a quality check (+ schedule): validation, SQL reads, registry calls."""

from __future__ import annotations

import inspect
import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from ...core.context import Ctx
from ...core.deps import is_admin
from ..quality_checks import templates

ASSERTION_TYPES = ("non_empty", "row_count_between", "scalar_threshold")
DEFAULT_SEVERITY = "warning"
SUGGEST_DAYS = 30


class Rejected(ValueError):
    """Bad request (HTTP 422)."""


class Forbidden(PermissionError):
    """Fingerprint belongs to someone else (HTTP 403)."""


class NotFound(LookupError):
    """No such fingerprint in query history (HTTP 404)."""


class Unavailable(RuntimeError):
    """A required feature is not installed (HTTP 503)."""


async def _maybe(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


def normalize_assertion(a: Any) -> dict[str, Any]:
    """Validate the assertion picker output. Returns {type, min, max} with numeric bounds or None."""
    if not isinstance(a, dict):
        raise Rejected("assertion is required")
    kind = a.get("type")
    if kind not in ASSERTION_TYPES:
        raise Rejected(f"assertion.type must be one of {list(ASSERTION_TYPES)}")
    lo, hi = _bound(a.get("min"), "min"), _bound(a.get("max"), "max")
    if kind == "non_empty":
        return {"type": kind, "min": None, "max": None}
    if kind == "row_count_between" and lo is None and hi is None:
        raise Rejected("row_count_between needs min and/or max")
    if kind == "scalar_threshold" and (lo is None) == (hi is None):
        raise Rejected("scalar_threshold needs exactly one of min or max")
    if lo is not None and hi is not None and lo > hi:
        raise Rejected("min must be <= max")
    return {"type": kind, "min": lo, "max": hi}


def _bound(v: Any, name: str) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise Rejected(f"assertion.{name} must be a finite number")
    return float(v)


def _num_sql(x: float) -> str:
    return format(Decimal(str(x)).normalize(), "f")


def build_check(sample_sql: str, assertion: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    """Map an assertion to (check kind, params, sql). custom_sql passes on a true/0 first cell, so boolean
    expressions are used for the count assertions; scalar_threshold compares the query's first cell."""
    lo, hi = assertion["min"], assertion["max"]
    if assertion["type"] == "non_empty":
        return "custom_sql", {}, f"SELECT count(*) > 0 FROM (\n{sample_sql}\n) AS profile_q"
    if assertion["type"] == "row_count_between":
        conds = []
        if lo is not None:
            conds.append(f"count(*) >= {_num_sql(lo)}")
        if hi is not None:
            conds.append(f"count(*) <= {_num_sql(hi)}")
        return "custom_sql", {}, f"SELECT {' AND '.join(conds)} FROM (\n{sample_sql}\n) AS profile_q"
    op, value = ("gte", lo) if lo is not None else ("lte", hi)
    return "scalar_threshold", {"op": op, "value": value}, sample_sql


def _target_fqn(row: dict[str, Any]) -> str:
    for t in list(row.get("input_tables") or []) or list(row.get("tables") or []):
        try:
            return templates.canonical_fqn(str(t))
        except templates.CheckSpecError:
            continue
    raise Rejected("this query reads no table that a quality check can target")


async def resolve(ctx: Ctx, fingerprint: str, caller: str) -> dict[str, Any]:
    """Resolve the fingerprint to the caller's own latest query (or any user's for admins).

    Raises Forbidden when the fingerprint exists only for other users, NotFound when it is unknown,
    Rejected for non-SELECT or table-less queries.
    """
    fp = (fingerprint or "").strip()
    if not fp:
        raise Rejected("fingerprint is required")
    cols = (
        "SELECT user_name, sql, query_type, end_time, input_tables, tables "
        "FROM query_events_completed WHERE NOT internal AND fingerprint = %s "
    )
    row = await ctx.db.fetchrow(cols + "AND user_name = %s ORDER BY end_time DESC LIMIT 1", fp, caller)
    if row is None:
        if not is_admin(caller, ctx.settings):
            other = await ctx.db.fetchval(
                "SELECT 1 FROM query_events_completed WHERE NOT internal AND fingerprint = %s LIMIT 1", fp
            )
            if other:
                raise Forbidden("this query belongs to another user")
            raise NotFound(f"no query with fingerprint {fp!r}")
        row = await ctx.db.fetchrow(cols + "ORDER BY end_time DESC LIMIT 1", fp)
        if row is None:
            raise NotFound(f"no query with fingerprint {fp!r}")
    owner = str(row["user_name"])
    if str(row.get("query_type") or "").upper() != "SELECT":
        raise Rejected("only SELECT queries can be scheduled as checks")
    try:
        sample = templates.validate_select(row.get("sql"))
    except templates.CheckSpecError as e:
        raise Rejected(str(e)) from e
    fqn = _target_fqn(row)
    return {
        "fingerprint": fp,
        "owner": owner,
        "fqn": fqn,
        "sample_sql": sample,
        "query_type": "SELECT",
        "suggested_cron": await suggested_cron(ctx, fp, owner, row.get("end_time")),
    }


async def suggested_cron(ctx: Ctx, fp: str, owner: str, latest: Any) -> str:
    """'0 <median UTC hour of this user's runs of this fingerprint> * * *' (same rule as user_profile)."""
    since = datetime.now(UTC) - timedelta(days=SUGGEST_DAYS)
    hour = await ctx.db.fetchval(
        "SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY extract(hour FROM end_time AT TIME ZONE 'UTC')::int) "
        "FROM query_events_completed WHERE NOT internal AND fingerprint = %s AND user_name = %s AND end_time >= %s",
        fp,
        owner,
        since,
    )
    if hour is None and isinstance(latest, datetime):
        hour = latest.astimezone(UTC).hour
    return f"0 {int(hour or 0)} * * *"


async def create_check(
    ctx: Ctx,
    *,
    fingerprint: str,
    caller: str,
    assertion: Any,
    cron: str | None = None,
    notify_channel_id: Any = None,
) -> dict[str, Any]:
    from ..quality_checks.service import Conflict

    a = normalize_assertion(assertion)
    plan = await resolve(ctx, fingerprint, caller)
    kind, params, sql = build_check(plan["sample_sql"], a)
    qc = ctx.registry.service("quality_checks")
    if qc is None:
        raise Unavailable("the quality_checks feature is not installed")
    use_cron = (cron or "").strip() or plan["suggested_cron"]
    spec = {
        "fqn": plan["fqn"],
        "name": f"profile:{plan['fingerprint'][:16]}",
        "kind": kind,
        "params": params,
        "sql": sql,
        "severity": DEFAULT_SEVERITY,
        "owner": plan["owner"],
        "enabled": True,
        "source_fingerprint": plan["fingerprint"],
        "created_by": caller,
        "cron": use_cron,
    }
    try:
        check = await _maybe(qc.create(spec))
    except Conflict as e:
        raise Rejected(str(e)) from e
    except ValueError as e:  # CheckSpecError and schedule cron errors
        raise Rejected(str(e)) from e

    schedule_id = None
    sched = ctx.registry.service("schedules")
    if sched is not None:
        scheds = await _maybe(sched.list_for_target("check", check["id"])) or []
        schedule_id = str(scheds[0]["id"]) if scheds else None

    warnings: list[str] = []
    subscription_id = None
    if notify_channel_id is not None:
        subs = ctx.registry.service("subscriptions")
        if subs is None or not hasattr(subs, "subscribe"):
            warnings.append("subscriptions is not installed; no subscription was created")
        else:
            sub = await _maybe(subs.subscribe(subject_fqn=plan["fqn"], subscriber=caller, channel_id=notify_channel_id))
            subscription_id = str(sub.get("id")) if isinstance(sub, dict) and sub.get("id") is not None else None

    return {
        "check_id": check["id"],
        "schedule_id": schedule_id,
        "fqn": plan["fqn"],
        "name": check["name"],
        "kind": kind,
        "cron": use_cron,
        "owner": plan["owner"],
        "subscription_id": subscription_id,
        "warnings": warnings,
    }
