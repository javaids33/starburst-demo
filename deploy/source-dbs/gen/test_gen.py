"""Unit tests for the src-gen statement planner (no database needed)."""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import gen


def cfg(**kw):
    base = {"targets": ("postgres",), "inserts": 2, "updates": 3, "delete_every": 10}
    base.update(kw)
    return gen.GenConfig(**base)


def test_inserts_use_fresh_ids_and_items():
    stmts = gen.plan_tick(random.Random(1), 1501, cfg(delete_every=0), tick=1)
    order_inserts = [p for s, p in stmts if s.startswith("INSERT INTO orders")]
    assert [p[0] for p in order_inserts] == [1501, 1502]
    item_inserts = [p for s, p in stmts if s.startswith("INSERT INTO order_items")]
    assert 2 <= len(item_inserts) <= 6
    for p in item_inserts:
        assert p[0] // 10 in (1501, 1502)  # order_item_id = order_id*10+k


def test_updates_bump_updated_at():
    stmts = gen.plan_tick(random.Random(2), 1501, cfg(delete_every=0), tick=1)
    updates = [s for s, _ in stmts if s.startswith("UPDATE orders")]
    assert len(updates) == 3
    assert all("updated_at = NOW()" in s for s in updates)


def test_delete_only_on_schedule_and_only_generated_ids():
    c = cfg(delete_every=10)
    off = gen.plan_tick(random.Random(3), 1600, c, tick=7)
    assert not any(s.startswith("DELETE") for s, _ in off)
    on = gen.plan_tick(random.Random(3), 1600, c, tick=10)
    deletes = [p[0] for s, p in on if s.startswith("DELETE FROM orders")]
    assert len(deletes) == 1
    assert gen.SEED_MAX_ORDER_ID < deletes[0] < 1600


def test_no_delete_when_only_seed_exists():
    on = gen.plan_tick(random.Random(4), 1501, cfg(delete_every=1), tick=5)
    assert not any(s.startswith("DELETE") for s, _ in on)


def test_config_from_env_and_pause_flag(tmp_path):
    c = gen.GenConfig.from_env({"GEN_TARGETS": "postgres, mysql", "GEN_PAUSE": "1", "GEN_INTERVAL": "2"})
    assert c.targets == ("postgres", "mysql")
    assert c.pause is True and c.interval == 2.0
    assert gen.is_paused(c)
    c2 = gen.GenConfig(pause=False, pause_file=str(tmp_path / "missing"))
    assert not gen.is_paused(c2)
    flag = tmp_path / "gen.pause"
    flag.write_text("")
    assert gen.is_paused(gen.GenConfig(pause=False, pause_file=str(flag)))


class FakeCursor:
    def __init__(self, log, row):
        self.log, self.row = log, row

    def execute(self, sql, params=()):
        self.log.append((sql, params))

    def fetchone(self):
        return self.row

    def close(self):
        pass


class FakeConn:
    def __init__(self, max_id=1500):
        self.statements = []
        self.max_id = max_id
        self.committed = 0
        self.rolled_back = 0

    def cursor(self):
        return FakeCursor(self.statements, (self.max_id,))

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rolled_back += 1


def test_run_tick_commits_once_per_tick():
    conn = FakeConn()
    n = gen.run_tick(conn, random.Random(5), cfg(delete_every=0), tick=1)
    assert n == len(conn.statements) - 1  # first statement is the MAX(order_id) probe
    assert conn.committed == 1 and conn.rolled_back == 0
