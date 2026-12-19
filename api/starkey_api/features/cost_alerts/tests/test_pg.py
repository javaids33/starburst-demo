"""Against real Postgres (needs STARKEY_TEST_DATABASE_URL; skipped otherwise).

Covers the unique alert key and the budget views.
"""

from datetime import UTC, datetime

import pytest

from starkey_api.features.cost_alerts import store
from starkey_api.features.cost_alerts.evaluate import evaluate
from starkey_api.testing import make_ctx

pytestmark = pytest.mark.pg_features("cost_model", "teams", "chargeback", "cost_alerts")


class _Incidents:
    def __init__(self) -> None:
        self.keys: list[str] = []

    async def open(self, kind, title, severity="warning", fqn=None, detail=None, dedup_key=None, source_feature=None):
        self.keys.append(dedup_key)
        return {}


async def _query(db, qid, cost, user="alice", end=None):
    await db.execute(
        "INSERT INTO cost_model_query (query_id, end_time, user_name, source, cost_total_usd, cost_cpu_usd, "
        "cost_mem_usd, cost_scan_usd) VALUES (%s, %s, %s, 'cli', %s, 0, 0, 0)",
        qid, end or datetime.now(UTC), user, cost,
    )  # fmt: skip


async def test_budget_and_query_rules_are_idempotent_per_day(pg_db):
    await _query(pg_db, "a", 6.0)
    await _query(pg_db, "b", 5.0)  # total 11.0 today, and not above a 5.0 per-query limit
    budget = await store.create_rule(pg_db, {"scope": "cluster", "kind": "daily_budget", "threshold": 10.0})
    per_query = await store.create_rule(pg_db, {"scope": "cluster", "kind": "query_cost", "threshold": 5.0})
    inc = _Incidents()
    ctx = make_ctx(db=pg_db)
    ctx.registry.register("service", "incidents", inc)

    assert await evaluate(ctx) == {"rules": 2, "alerts": 2}
    assert await evaluate(ctx) == {"rules": 2, "alerts": 0}

    alerts = await store.list_alerts(pg_db, rule_id=budget["id"])
    assert alerts["total"] == 1 and alerts["items"][0]["observed"] == pytest.approx(11.0)
    per_q = await store.list_alerts(pg_db, rule_id=per_query["id"])
    assert per_q["total"] == 1 and per_q["items"][0]["observed"] == pytest.approx(6.0)
    assert len(inc.keys) == 2 and all(k.startswith("cost:") for k in inc.keys)


async def test_monthly_budget_pct_reads_budget_view(pg_db):
    await pg_db.execute("INSERT INTO teams_teams (name, monthly_budget_usd) VALUES ('finance', 5)")
    await _query(pg_db, "f1", 4.5, user="carol")  # 90% of 5.0 budget, unassigned team -> not finance
    await pg_db.execute("INSERT INTO chargeback_query_team (query_id, team) VALUES ('f1', 'finance')")
    rule = await store.create_rule(pg_db, {"scope": "team", "scope_value": "finance", "kind": "monthly_budget_pct",
                                           "threshold": 80})  # fmt: skip
    ctx = make_ctx(db=pg_db)
    assert await evaluate(ctx) == {"rules": 1, "alerts": 1}
    assert (await store.list_alerts(pg_db, rule_id=rule["id"]))["items"][0]["scope_value"] == "finance"
    assert await evaluate(ctx) == {"rules": 1, "alerts": 0}
