#!/usr/bin/env python3
"""Idempotent demo releases on the shared catalog (needs scripts/seed/shared_catalog.py to have run).

Creates two releases through the releases API, matched by name:

  1. "Add steward column to marketing status summary": an ADD COLUMN on a hot mart table, planned, approved and
     applied (state `applied`, with rollback info recorded per step).
  2. "Q1 reporting refresh": an ADD COLUMN on a supply mart table plus a CREATE OR REPLACE VIEW on a hot finance
     view (adds an as_of column), planned, approved and scheduled for 7 days ahead at 06:00 UTC (state `scheduled`;
     it appears on the Calendar as a release). Re-running keeps it upcoming: when the scheduled release is less than
     48 hours away it is rescheduled 7 days ahead, and when it was already applied a fresh one is scheduled.

Usage:  python scripts/seed/releases.py [--api http://localhost:8700] [--dry-run]
Exit status 1 when a step failed.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from demo_config import Api, ApiError

APPLIED_NAME = "Add steward column to marketing status summary"
SCHEDULED_NAME = "Q1 reporting refresh"
TABLE_A = "iceberg.marketing_mart.orders_status_summary_apac"
TABLE_B = "iceberg.supply_mart.lineitem_shipmode_mix_emea"
VIEW_B = "iceberg.finance_mart.lineitem_returns_by_flag_weekly"


MIN_LEAD = timedelta(hours=48)
LEAD_DAYS = 7


def tomorrow_6utc(now: datetime | None = None) -> datetime:
    n = (now or datetime.now(UTC)).astimezone(UTC)
    return datetime(n.year, n.month, n.day, 6, 0, tzinfo=UTC) + timedelta(days=1)


def upcoming_6utc(now: datetime | None = None) -> datetime:
    """06:00 UTC, LEAD_DAYS days after today."""
    n = (now or datetime.now(UTC)).astimezone(UTC)
    return datetime(n.year, n.month, n.day, 6, 0, tzinfo=UTC) + timedelta(days=LEAD_DAYS)


def parse_ts(v: str) -> datetime:
    return datetime.fromisoformat(v).astimezone(UTC)


def needs_reschedule(window_start: str | None, now: datetime | None = None) -> bool:
    """True when a scheduled release is missing a window or is less than MIN_LEAD away."""
    if not window_start:
        return True
    return parse_ts(window_start) - (now or datetime.now(UTC)) < MIN_LEAD


def add_column_sql(table: str, column: str, typ: str = "varchar") -> str:
    return f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS "{column}" {typ}'


def replace_view_sql(view: str, old_sql: str, extra: str = "CURRENT_DATE AS as_of") -> str:
    return f"CREATE OR REPLACE VIEW {view} AS\nSELECT t.*, {extra}\nFROM (\n{old_sql.strip().rstrip(';')}\n) t"


def find(api: Api, name: str) -> dict[str, Any] | None:
    for r in api.get("/api/v1/releases?limit=500")["items"]:
        if r["name"] == name:
            return r
    return None


def ensure_applied(api: Api, log: Any) -> None:
    cur = find(api, APPLIED_NAME)
    if cur:
        log(f"  '{APPLIED_NAME}': already {cur['state']}")
        return
    rel = api.call("POST", "/api/v1/releases?plan=true", {
        "name": APPLIED_NAME, "target_env": "prod", "catalog": "iceberg", "source_kind": "ddl",
        "description": "Data stewardship: record who stewards each mart. Additive, no downstream breakage.",
        "source": {"statements": [add_column_sql(TABLE_A, "steward")]},
    })
    if rel.get("plan_error") or rel["summary"].get("errors"):
        raise ApiError(422, f"plan failed: {rel.get('plan_error') or rel['summary']}")
    api.call("POST", f"/api/v1/releases/{rel['id']}/approve")
    done = api.call("POST", f"/api/v1/releases/{rel['id']}/apply?wait=true")
    log(f"  '{APPLIED_NAME}': {done['state']} (#{rel['id']})")
    if done["state"] != "applied":
        raise ApiError(500, f"apply ended {done['state']}: {done.get('error')}")


def ensure_scheduled(api: Api, log: Any) -> None:
    same = [r for r in api.get("/api/v1/releases?limit=500")["items"] if r["name"] == SCHEDULED_NAME]
    live = max((r for r in same if r["state"] in ("scheduled", "approved")), key=lambda r: r["id"], default=None)
    if live and live["state"] == "scheduled" and not needs_reschedule(live.get("window_start")):
        log(f"  '{SCHEDULED_NAME}': already scheduled for {live['window_start']}")
        return
    if live:  # approved but unscheduled, or scheduled too close: (re)schedule it 7 days ahead
        when = upcoming_6utc()
        out = api.call("POST", f"/api/v1/releases/{live['id']}/schedule", {"window_start": when.isoformat()})
        log(f"  '{SCHEDULED_NAME}': rescheduled to {when:%Y-%m-%d %H:%M} UTC ({out['state']}, #{live['id']})")
        return
    if same and any(r["state"] not in ("applied", "failed", "cancelled", "rolled_back") for r in same):
        log(f"  '{SCHEDULED_NAME}': already {same[0]['state']}")
        return
    exp = api.get("/api/v1/releases/export?catalog=iceberg&schemas=finance_mart")
    view = exp["schemas"].get("finance_mart", {}).get("views", {}).get(VIEW_B.split(".")[2])
    stmts = [add_column_sql(TABLE_B, "reviewed_by")]
    if view:
        stmts.append(replace_view_sql(VIEW_B, view["sql"]))
    rel = api.call("POST", "/api/v1/releases?plan=true", {
        "name": SCHEDULED_NAME, "target_env": "prod", "catalog": "iceberg", "source_kind": "ddl",
        "description": "Quarter-start reporting changes, applied in the 06:00 UTC window before the dashboards refresh.",
        "source": {"statements": stmts},
    })
    if rel.get("plan_error") or rel["summary"].get("errors"):
        raise ApiError(422, f"plan failed: {rel.get('plan_error') or rel['summary']}")
    api.call("POST", f"/api/v1/releases/{rel['id']}/approve")
    when = upcoming_6utc()
    out = api.call("POST", f"/api/v1/releases/{rel['id']}/schedule", {"window_start": when.isoformat()})
    log(f"  '{SCHEDULED_NAME}': {out['state']} for {when:%Y-%m-%d %H:%M} UTC, risk {out['risk']} (#{rel['id']})")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--api", default="http://localhost:8700")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    api = Api(args.api, "admin")
    log = print
    if args.dry_run:
        log(f"releases: would create '{APPLIED_NAME}' (applied) and '{SCHEDULED_NAME}' ({upcoming_6utc():%Y-%m-%d %H:%M} UTC)")
        return 0
    try:
        feats = {f["id"]: f["status"] for f in api.get("/api/v1/features")}
        if feats.get("releases") != "ok":
            log("releases: feature not installed; skipping")
            return 0
        log("== releases")
        ensure_applied(api, log)
        ensure_scheduled(api, log)
    except ApiError as e:
        print(f"ERROR {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
