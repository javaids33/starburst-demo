"""Worker (60s): compare sensitive reads with the consumer registry and flag audience-scope violations.

Idempotent: reads are re-aggregated over a rolling window and upserted; a flag that exists (open, acknowledged or
waived) is only touched for last_seen, so waivers stick and an incident opens exactly once per new flag.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

log = logging.getLogger("console.gov_audience_flagging")

INTERVAL_S = 60.0
LOOKBACK_DAYS = 30
SCOPE_RANK = {"team": 0, "org": 1, "external": 2}
DEFAULT_MAX_SCOPE = "org"
UNREGISTERED = "unregistered consumer"

_READS = (
    "SELECT user_name, source, client_tags, fqn, column_name, sensitivity, max(ts) AS last_seen "
    "FROM gov_sensitive_reads_v WHERE ts > now() - make_interval(days => %s) "
    "GROUP BY user_name, source, client_tags, fqn, column_name, sensitivity"
)

_UPSERT = (
    "INSERT INTO gov_audience_flagging_flags "
    "(consumer_id, consumer_label, fqn, column_name, sensitivity, reason, first_seen, last_seen) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (consumer_label, fqn, column_name) DO UPDATE SET "
    "last_seen = GREATEST(gov_audience_flagging_flags.last_seen, EXCLUDED.last_seen) "
    "RETURNING id, status, (xmax = 0) AS inserted"
)


def exceeds(scope: str | None, allowed: str | None) -> bool:
    return SCOPE_RANK.get(scope or "", 0) > SCOPE_RANK.get(allowed or DEFAULT_MAX_SCOPE, SCOPE_RANK[DEFAULT_MAX_SCOPE])


def evaluate(read: dict[str, Any], consumer: dict[str, Any] | None, policy: dict[str, str], is_person: bool
             ) -> dict[str, Any] | None:
    """Return {label, consumer_id, reason} when this read should be flagged, else None."""
    if consumer is not None:
        allowed = policy.get(read["sensitivity"], DEFAULT_MAX_SCOPE)
        scope = consumer.get("audience_scope")
        if not exceeds(scope, allowed):
            return None
        return {
            "label": consumer["name"], "consumer_id": consumer.get("id"),
            "reason": f"audience scope {scope} exceeds {allowed} allowed for {read['sensitivity']}",
        }
    user = read.get("user_name")
    if user and not is_person:
        return {"label": user, "consumer_id": None, "reason": UNREGISTERED}
    return None


async def tick(ctx) -> int:  # noqa: ANN001
    """One pass; returns the number of new flags."""
    reads = await ctx.db.fetch(_READS, LOOKBACK_DAYS)
    if not reads:
        return 0
    policy = {
        r["sensitivity"]: r["max_audience_scope"]
        for r in await ctx.db.fetch("SELECT sensitivity, max_audience_scope FROM gov_audience_flagging_policy")
    }
    people = {r["user_name"] for r in await ctx.db.fetch("SELECT DISTINCT user_name FROM teams_members")} \
        if ctx.registry.service("teams") is not None else None
    impact = ctx.registry.service("impact_analysis")
    incidents = ctx.registry.service("incidents")
    cache: dict[tuple[Any, ...], dict[str, Any] | None] = {}
    new = 0
    for r in reads:
        key = (r["user_name"], r["source"], tuple(r["client_tags"] or ()))
        if key not in cache:
            cache[key] = None
            if impact is not None:
                cache[key] = await impact.match_consumer(r["user_name"], r["source"], list(r["client_tags"] or []))
        is_person = people is None or r["user_name"] in people
        hit = evaluate(r, cache[key], policy, is_person)
        if hit is None:
            continue
        row = await ctx.db.fetchrow(
            _UPSERT, hit["consumer_id"], hit["label"], r["fqn"], r["column_name"], r["sensitivity"], hit["reason"],
            r["last_seen"], r["last_seen"],
        )
        if row and row.get("inserted"):
            new += 1
            if incidents is not None:
                await incidents.open(
                    kind="sensitive_exposure", severity="warning", fqn=r["fqn"],
                    title=f"{r['sensitivity']} column {r['fqn']}.{r['column_name']} feeds {hit['label']}",
                    detail={"flag_id": row["id"], "consumer": hit["label"], "column": r["column_name"],
                            "sensitivity": r["sensitivity"], "reason": hit["reason"]},
                    dedup_key=f"audience:{row['id']}", source_feature="gov_audience_flagging",
                )
    return new


async def run(ctx) -> None:  # noqa: ANN001
    while True:
        try:
            await tick(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("gov_audience_flagging worker failed")
        await asyncio.sleep(INTERVAL_S)
