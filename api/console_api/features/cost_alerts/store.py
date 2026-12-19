"""Rule and alert persistence (no evaluation logic here)."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import HTTPException

SCOPES = ("cluster", "team", "user")
KINDS = ("daily_spike", "daily_budget", "query_cost", "monthly_budget_pct")


def row_out(r: dict[str, Any] | None) -> dict[str, Any] | None:
    if r is None:
        return None
    out = dict(r)
    for k in ("threshold", "observed"):
        if k in out and out[k] is not None:
            out[k] = float(out[k])
    return out


def validate_rule(scope: str, scope_value: str | None, kind: str) -> str:
    """Return the normalised scope_value or raise 422 for an invalid scope/kind combination."""
    if scope not in SCOPES:
        raise HTTPException(422, f"scope must be one of {list(SCOPES)}")
    if kind not in KINDS:
        raise HTTPException(422, f"kind must be one of {list(KINDS)}")
    value = (scope_value or "").strip()
    if scope == "cluster" and value:
        raise HTTPException(422, "cluster rules take no scope_value")
    if kind == "monthly_budget_pct" and scope != "team":
        raise HTTPException(422, "monthly_budget_pct rules must use team scope")
    return value


async def list_rules(db: Any, enabled_only: bool = False) -> list[dict[str, Any]]:
    where = "WHERE enabled" if enabled_only else ""
    rows = await db.fetch(f"SELECT * FROM cost_alerts_rules {where} ORDER BY id")
    return [row_out(r) or {} for r in rows]


async def get_rule(db: Any, rule_id: int) -> dict[str, Any] | None:
    return row_out(await db.fetchrow("SELECT * FROM cost_alerts_rules WHERE id = %s", rule_id))


async def create_rule(db: Any, body: dict[str, Any]) -> dict[str, Any]:
    value = validate_rule(body["scope"], body.get("scope_value"), body["kind"])
    row = await db.fetchrow(
        "INSERT INTO cost_alerts_rules (scope, scope_value, kind, threshold, enabled) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING *",
        body["scope"], value, body["kind"], body["threshold"], body.get("enabled", True),
    )  # fmt: skip
    return row_out(row) or {}


async def update_rule(db: Any, rule_id: int, body: dict[str, Any]) -> dict[str, Any] | None:
    value = validate_rule(body["scope"], body.get("scope_value"), body["kind"])
    row = await db.fetchrow(
        "UPDATE cost_alerts_rules SET scope = %s, scope_value = %s, kind = %s, threshold = %s, enabled = %s, "
        "updated_at = now() WHERE id = %s RETURNING *",
        body["scope"], value, body["kind"], body["threshold"], body.get("enabled", True), rule_id,
    )  # fmt: skip
    return row_out(row)


async def delete_rule(db: Any, rule_id: int) -> bool:
    return await db.execute("DELETE FROM cost_alerts_rules WHERE id = %s", rule_id) > 0


async def list_alerts(
    db: Any,
    *,
    rule_id: int | None = None,
    day: date | None = None,
    scope_value: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    where, args = ["TRUE"], []
    if rule_id is not None:
        where.append("a.rule_id = %s")
        args.append(rule_id)
    if day is not None:
        where.append("a.day = %s")
        args.append(day)
    if scope_value is not None:
        where.append("a.scope_value = %s")
        args.append(scope_value)
    w = " AND ".join(where)
    rows = await db.fetch(
        "SELECT a.*, r.scope, r.kind FROM cost_alerts_alerts a JOIN cost_alerts_rules r ON r.id = a.rule_id "
        f"WHERE {w} ORDER BY a.day DESC, a.id DESC LIMIT %s OFFSET %s",
        *args, limit, offset,
    )  # fmt: skip
    total = await db.fetchval(
        f"SELECT count(*) FROM cost_alerts_alerts a JOIN cost_alerts_rules r ON r.id = a.rule_id WHERE {w}", *args
    )
    return {"items": [row_out(r) or {} for r in rows], "total": int(total or 0)}
