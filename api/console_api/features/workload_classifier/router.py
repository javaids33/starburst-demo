"""HTTP API: /api/v1/workload_classifier (rules CRUD, rule test, reclassify, breakdown, sources, affected)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin
from console_api.core.sqlsafe import fqn, parse_fqn
from console_api.core.timeparse import parse_since

from .classify import classify, validate_regex
from .store import load_rules, write_classes

router = APIRouter()

RECLASSIFY_BATCH = 1000
AFFECTED_TYPES = ("dashboard", "prod_app")
GROUP_BY = {"type", "user", "app"}
BUCKETS = {"hour", "day"}
RULE_FIELDS = ("priority", "name", "workload_type", "match_field", "match_op", "pattern", "enabled", "criticality")

WorkloadType = Literal["adhoc", "dashboard", "workflow", "prod_app", "unknown"]
MatchField = Literal["source", "client_tag", "client_info", "user", "user_agent", "query_type"]
MatchOp = Literal["equals", "prefix", "regex", "contains"]
Criticality = Literal["low", "normal", "high", "critical"]


class RuleIn(BaseModel):
    priority: int
    name: str = Field(min_length=1, max_length=120)
    workload_type: WorkloadType
    match_field: MatchField
    match_op: MatchOp
    pattern: str = Field(min_length=1, max_length=1000)
    enabled: bool = True
    criticality: Criticality = "normal"

    @model_validator(mode="after")
    def _check_regex(self) -> RuleIn:
        if self.match_op == "regex":
            err = validate_regex(self.pattern)
            if err:
                raise ValueError(err)
        return self


class RulePatch(BaseModel):
    priority: int | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    workload_type: WorkloadType | None = None
    match_field: MatchField | None = None
    match_op: MatchOp | None = None
    pattern: str | None = Field(default=None, min_length=1, max_length=1000)
    enabled: bool | None = None
    criticality: Criticality | None = None


class RuleTest(BaseModel):
    source: str | None = None
    client_tags: list[str] = Field(default_factory=list)
    user: str | None = None
    client_info: str | None = None
    user_agent: str | None = None
    query_type: str | None = None

    @field_validator("client_tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        return [t for t in v if isinstance(t, str)]


def _since(value: str) -> datetime:
    try:
        return parse_since(value)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


def _check_enum(value: str, allowed: set[str] | tuple[str, ...], name: str) -> None:
    if value not in allowed:
        raise HTTPException(422, f"{name} must be one of {sorted(allowed)}")


# ---------------------------------------------------------------- rules


@router.get("/rules")
async def list_rules(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await ctx.db.fetch("SELECT * FROM workload_classifier_rules ORDER BY priority, id")
    return {"items": rows, "total": len(rows)}


@router.post("/rules", status_code=201, dependencies=[Depends(require_admin)])
async def create_rule(body: RuleIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    row = await ctx.db.fetchrow(
        "INSERT INTO workload_classifier_rules "
        "(priority, name, workload_type, match_field, match_op, pattern, enabled, criticality) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
        body.priority,
        body.name,
        body.workload_type,
        body.match_field,
        body.match_op,
        body.pattern,
        body.enabled,
        body.criticality,
    )
    return row or {}


@router.patch("/rules/{rule_id}", dependencies=[Depends(require_admin)])
async def update_rule(rule_id: int, body: RulePatch, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    current = await ctx.db.fetchrow("SELECT * FROM workload_classifier_rules WHERE id = %s", rule_id)
    if current is None:
        raise HTTPException(404, "rule not found")
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        return current
    merged = {f: current[f] for f in RULE_FIELDS}
    merged.update(changes)
    try:
        RuleIn(**merged)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False, include_input=False)) from e
    # column names come from the RulePatch model fields, never from user input
    sets = ", ".join(f"{col} = %s" for col in changes)
    row = await ctx.db.fetchrow(
        f"UPDATE workload_classifier_rules SET {sets}, updated_at = now() WHERE id = %s RETURNING *",
        *changes.values(),
        rule_id,
    )
    return row or {}


@router.delete("/rules/{rule_id}", dependencies=[Depends(require_admin)])
async def delete_rule(rule_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    n = await ctx.db.execute("DELETE FROM workload_classifier_rules WHERE id = %s", rule_id)
    if not n:
        raise HTTPException(404, "rule not found")
    return {"deleted": rule_id}


@router.post("/rules/test")
async def rule_test(body: RuleTest, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    """Classify a sample query against the enabled rules. Read-only: writes nothing."""
    event = body.model_dump()
    event["user_name"] = body.user
    rules = await load_rules(ctx.db)
    c = classify(rules, event)
    rule = next((r for r in rules if r["id"] == c.rule_id), None) if c.rule_id is not None else None
    return {
        "matched": rule is not None,
        "rule": rule,
        "workload_type": c.workload_type,
        "app_name": c.app_name,
        "criticality": c.criticality,
    }


# ---------------------------------------------------------------- classification


@router.post("/reclassify", dependencies=[Depends(require_admin)])
async def reclassify(days: int = Query(7, ge=1, le=365), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    """Re-run the current rules over completed queries of the last `days` days (keyset batches)."""
    rules = await load_rules(ctx.db)
    since = datetime.now(UTC) - timedelta(days=days)
    last_seq = 0
    total = 0
    while True:
        rows = await ctx.db.fetch(
            "SELECT e.* FROM query_events_completed e "
            "WHERE NOT e.internal AND e.end_time >= %s AND e.completed_seq > %s "
            "ORDER BY e.completed_seq LIMIT %s",
            since,
            last_seq,
            RECLASSIFY_BATCH,
        )
        if not rows:
            break
        await write_classes(ctx.db, rows, rules)
        total += len(rows)
        last_seq = max(int(r["completed_seq"]) for r in rows)
    return {"days": days, "reclassified": total}


@router.get("/breakdown")
async def breakdown(
    group_by: str = Query("type"),
    since: str = Query("24h"),
    bucket: str = Query("hour"),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    """Completed, non-internal queries per bucket and key: queries, cpu_s, wall_s."""
    _check_enum(group_by, GROUP_BY, "group_by")
    _check_enum(bucket, BUCKETS, "bucket")
    start = _since(since)
    key_sql = {
        "type": "COALESCE(qc.workload_type, 'unknown')",
        "user": "COALESCE(e.user_name, 'unknown')",
        "app": "COALESCE(qc.app_name, e.source, 'unknown')",
    }[group_by]
    rows = await ctx.db.fetch(
        "SELECT date_trunc(%s, e.end_time) AS bucket, " + key_sql + " AS key, "
        "count(*) AS queries, COALESCE(sum(e.cpu_s), 0) AS cpu_s, COALESCE(sum(e.wall_s), 0) AS wall_s "
        "FROM query_events_completed e "
        "LEFT JOIN workload_classifier_query_class qc ON qc.query_id = e.query_id "
        "WHERE NOT e.internal AND e.end_time >= %s "
        "GROUP BY 1, 2 ORDER BY 1, 2",
        bucket,
        start,
    )
    return {"items": rows, "total": len(rows)}


@router.get("/sources")
async def sources(since: str = Query("7d"), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    """Source discovery: sources seen in the window, with the type the rules give a source-only query."""
    start = _since(since)
    rows = await ctx.db.fetch(
        "SELECT e.source AS source, count(*) AS queries, max(e.end_time) AS last_seen "
        "FROM query_events_completed e "
        "WHERE NOT e.internal AND e.source IS NOT NULL AND e.end_time >= %s "
        "GROUP BY e.source ORDER BY queries DESC, e.source LIMIT 200",
        start,
    )
    rules = await load_rules(ctx.db)
    items = []
    for r in rows:
        c = classify(rules, {"source": r["source"], "client_tags": []})
        items.append(
            {
                **r,
                "source_workload_type": c.workload_type,
                "rule_id": c.rule_id,
            }
        )
    return {"items": items, "total": len(items)}


@router.get("/affected")
async def affected(
    table: str = Query(..., min_length=1, max_length=500),
    days: int = Query(7, ge=1, le=90),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    """Dashboard and prod_app apps that read `table` in the last `days` days."""
    try:
        parts = parse_fqn(table)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if len(parts) != 3:
        raise HTTPException(422, "table must be catalog.schema.table")
    canonical = fqn(*parts)
    since = datetime.now(UTC) - timedelta(days=days)
    rows = await ctx.db.fetch(
        "SELECT v.app_name, v.workload_type, v.criticality, count(*) AS queries, max(e.end_time) AS last_seen "
        "FROM query_events_completed e "
        "JOIN workload_classifier_v v ON v.query_id = e.query_id "
        "WHERE NOT e.internal AND e.tables @> ARRAY[%s]::text[] AND e.end_time >= %s "
        "AND v.workload_type = ANY(%s) "
        "GROUP BY v.app_name, v.workload_type, v.criticality "
        "ORDER BY queries DESC, v.app_name",
        canonical,
        since,
        list(AFFECTED_TYPES),
    )
    return {"table": canonical, "items": rows, "total": len(rows)}
