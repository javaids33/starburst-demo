"""GOLDEN fixture for features that consume usage (health_score, autocomplete, impact_analysis, ...).

Dependents seed GOLDEN["table_daily"] into usage_table_daily (relative days: 0 = today) and may assert the
resulting view rows / endpoint shapes below. Shapes are the producer contract; do not change them silently.
"""

from __future__ import annotations

GOLDEN = {
    # (days_ago, fqn, user_name, queries, bytes_read, rows_read, failed)
    "table_daily": [
        (0, "iceberg.sales.orders", "alice", 2, 2000, 20, 0),
        (1, "iceberg.sales.orders", "bob", 1, 1000, 10, 0),
        (2, "iceberg.sales.customers", "alice", 1, 500, 5, 1),
    ],
    # starkey_public.usage_table_30d / usage_popularity expectations for the rows above
    "usage_table_30d": {
        "iceberg.sales.orders": {"queries": 3, "distinct_users": 2, "score": 9},
        "iceberg.sales.customers": {"queries": 1, "distinct_users": 1, "score": 4},
    },
    "usage_popularity": {
        "iceberg.sales.orders": {"reads_30d": 3, "users_30d": 2},
        "iceberg.sales.customers": {"reads_30d": 1, "users_30d": 1},
    },
    # GET /api/v1/usage/popularity?fqns=iceberg.sales.orders,iceberg.sales.nope
    "popularity_response": {
        "items": [
            {"fqn": "iceberg.sales.orders", "reads_30d": 3, "users_30d": 2},
            {"fqn": "iceberg.sales.nope", "reads_30d": 0, "users_30d": 0},
        ],
        "total": 2,
    },
}
