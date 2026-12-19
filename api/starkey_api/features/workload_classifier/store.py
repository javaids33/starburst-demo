"""Database access shared by the worker, the reclassify endpoint and the rules API."""

from __future__ import annotations

from typing import Any

from .classify import Classification, classify

UPSERT_CLASS_SQL = (
    "INSERT INTO workload_classifier_query_class (query_id, workload_type, rule_id, app_name, classified_at) "
    "VALUES (%s, %s, %s, %s, now()) "
    "ON CONFLICT (query_id) DO UPDATE SET workload_type = EXCLUDED.workload_type, rule_id = EXCLUDED.rule_id, "
    "app_name = EXCLUDED.app_name, classified_at = EXCLUDED.classified_at"
)


async def load_rules(db: Any) -> list[dict[str, Any]]:
    """Enabled rules in evaluation order."""
    return await db.fetch("SELECT * FROM workload_classifier_rules WHERE enabled ORDER BY priority, id")


async def write_classes(db: Any, events: list[dict[str, Any]], rules: list[dict[str, Any]]) -> list[Classification]:
    results = [classify(rules, e) for e in events]
    params = [(e["query_id"], c.workload_type, c.rule_id, c.app_name) for e, c in zip(events, results, strict=True)]
    if params:
        await db.executemany(UPSERT_CLASS_SQL, params)
    return results
