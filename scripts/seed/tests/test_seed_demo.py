"""Unit tests for scripts/seed/seed_demo.py (no Trino needed)."""

from __future__ import annotations

import seed_demo


def test_demo_plan_from_empty_creates_schema_table_and_two_batches():
    steps = seed_demo.plan_demo(set(), {})
    assert steps[0] == "CREATE SCHEMA iceberg.demo"
    assert steps[1].startswith("CREATE TABLE iceberg.demo.t (")
    assert sum(s.startswith("INSERT INTO iceberg.demo.t VALUES") for s in steps) >= seed_demo.MIN_SNAPSHOTS


def test_demo_plan_skips_schema_when_it_exists():
    steps = seed_demo.plan_demo({"demo"}, {})
    assert not any(s.startswith("CREATE SCHEMA") for s in steps)
    assert steps[0].startswith("CREATE TABLE iceberg.demo.t")


def test_demo_plan_leaves_an_existing_table_alone():
    assert seed_demo.plan_demo({"demo"}, {"t": "BASE TABLE"}) == []
