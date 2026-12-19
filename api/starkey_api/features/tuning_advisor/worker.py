"""Rule engine run + periodic worker (every 15 min over a 24h window)."""

from __future__ import annotations

import asyncio
from typing import Any

from psycopg.types.json import Jsonb

from .rules import Finding, Window, discover, severity_rank

INTERVAL_S = 900.0
DEFAULT_WINDOW_H = 24.0

UPSERT = """
INSERT INTO tuning_advisor_findings
    (rule_id, severity, scope_type, scope_name, title, recommendation, evidence, suggested_change)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (rule_id, scope_name) DO UPDATE SET
    severity = EXCLUDED.severity, scope_type = EXCLUDED.scope_type, title = EXCLUDED.title,
    recommendation = EXCLUDED.recommendation, evidence = EXCLUDED.evidence,
    suggested_change = EXCLUDED.suggested_change, last_seen = now(),
    status = CASE WHEN tuning_advisor_findings.status = 'open' THEN 'open'
                  WHEN %s THEN 'open' ELSE tuning_advisor_findings.status END,
    baseline_severity = CASE WHEN tuning_advisor_findings.status <> 'open' AND %s
                             THEN NULL ELSE tuning_advisor_findings.baseline_severity END
RETURNING id
"""


def reopens(status: str, baseline: str | None, new_severity: str) -> bool:
    """A dismissed/applied finding reappears only when its severity gets worse than when it was closed."""
    return status != "open" and severity_rank(new_severity) > severity_rank(baseline)


async def save_finding(ctx: Any, f: Finding) -> int:
    cur = await ctx.db.fetchrow(
        "SELECT status, baseline_severity FROM tuning_advisor_findings WHERE rule_id = %s AND scope_name = %s",
        f.rule_id, f.scope_name,
    )
    reopen = bool(cur) and reopens(cur["status"], cur.get("baseline_severity"), f.severity)
    row = await ctx.db.fetchrow(
        UPSERT, f.rule_id, f.severity, f.scope_type, f.scope_name, f.title, f.recommendation,
        Jsonb(f.evidence), Jsonb(f.suggested_change), reopen, reopen,
    )
    return int(row["id"]) if row else 0


async def run_rules(ctx: Any, window_hours: float = DEFAULT_WINDOW_H) -> dict[str, Any]:
    """Evaluate every discovered rule and upsert findings. Idempotent: re-running updates last_seen only."""
    window = Window(hours=window_hours)
    found = 0
    errors: dict[str, str] = {}
    rules = discover()
    for mod in rules:
        try:
            findings = await mod.evaluate(ctx, window)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # one broken rule must not stop the others
            ctx.log.exception("tuning rule %s failed", mod.RULE_ID)
            errors[mod.RULE_ID] = str(e)
            continue
        for f in findings:
            await save_finding(ctx, f)
            found += 1
    return {"rules": [m.RULE_ID for m in rules], "findings": found, "errors": errors}


async def run(ctx: Any) -> None:
    while True:
        try:
            await run_rules(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("tuning_advisor run failed; retrying")
        await asyncio.sleep(INTERVAL_S)
