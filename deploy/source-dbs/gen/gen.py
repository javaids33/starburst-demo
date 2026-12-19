"""src-gen: keeps the source OLTP databases (Postgres and MySQL, database `shop`) changing.

Every GEN_INTERVAL seconds (default 5) each target gets one transaction that:
  * inserts GEN_INSERTS new orders (each with 1-3 order_items),
  * updates GEN_UPDATES random orders (status change, total bump, updated_at = NOW()),
  * every GEN_DELETE_EVERY ticks, deletes one generated order (id above the seed range).

Pause with GEN_PAUSE=1 at start, or at runtime create the file GEN_PAUSE_FILE
(default /tmp/gen.pause): `docker exec trino-console-src-gen-1 touch /tmp/gen.pause`.
"""

from __future__ import annotations

import logging
import os
import random
import sys
import time
from dataclasses import dataclass

log = logging.getLogger("src-gen")

# Seed data occupies order_id 1..SEED_MAX_ORDER_ID (see deploy/source-dbs/*/01-shop.sql).
# Generated orders always get ids above it, so deletes never touch the seed.
SEED_MAX_ORDER_ID = 1500
SEED_CUSTOMERS = 1200
STATUSES = ("placed", "paid", "shipped", "delivered")
SKUS = 300
ITEM_INSERT = (
    "INSERT INTO order_items (order_item_id, order_id, sku, qty, price_cents, updated_at) "
    "VALUES (%s, %s, %s, %s, %s, NOW())"
)


@dataclass
class GenConfig:
    targets: tuple[str, ...] = ("postgres", "mysql")
    interval: float = 5.0
    inserts: int = 5
    updates: int = 3
    delete_every: int = 10
    pause: bool = False
    pause_file: str = "/tmp/gen.pause"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> GenConfig:
        e = os.environ if env is None else env
        raw_targets = e.get("GEN_TARGETS", "postgres,mysql")
        targets = tuple(t.strip() for t in raw_targets.split(",") if t.strip())
        return cls(
            targets=targets,
            interval=float(e.get("GEN_INTERVAL", "5")),
            inserts=int(e.get("GEN_INSERTS", "5")),
            updates=int(e.get("GEN_UPDATES", "3")),
            delete_every=int(e.get("GEN_DELETE_EVERY", "10")),
            pause=e.get("GEN_PAUSE", "").lower() in ("1", "true", "yes"),
            pause_file=e.get("GEN_PAUSE_FILE", "/tmp/gen.pause"),
        )


Statement = tuple[str, tuple]


def plan_tick(rng: random.Random, next_order_id: int, cfg: GenConfig, tick: int) -> list[Statement]:
    """Return the dialect-neutral statements (%s placeholders, NOW()) for one tick.

    Pure function: no database access, so it is unit-tested directly.
    """
    stmts: list[Statement] = []
    for i in range(cfg.inserts):
        oid = next_order_id + i
        cust = rng.randint(1, SEED_CUSTOMERS)
        stmts.append((
            "INSERT INTO orders (order_id, customer_id, status, total_cents) VALUES (%s, %s, %s, %s)",
            (oid, cust, rng.choice(STATUSES[:2]), rng.randint(500, 20500)),
        ))
        for k in range(1, rng.randint(1, 3) + 1):
            stmts.append((
                ITEM_INSERT,
                (oid * 10 + k, oid, f"SKU-{rng.randint(1, SKUS)}", rng.randint(1, 3), rng.randint(100, 5100)),
            ))
    high = max(1, next_order_id - 1)
    for _ in range(cfg.updates):
        oid = rng.randint(1, high)
        stmts.append((
            "UPDATE orders SET status = %s, total_cents = total_cents + %s, updated_at = NOW() WHERE order_id = %s",
            (rng.choice(STATUSES), rng.randint(-100, 500), oid),
        ))
    if cfg.delete_every > 0 and tick % cfg.delete_every == 0 and high > SEED_MAX_ORDER_ID:
        oid = rng.randint(SEED_MAX_ORDER_ID + 1, high)
        stmts.append(("DELETE FROM order_items WHERE order_id = %s", (oid,)))
        stmts.append(("DELETE FROM orders WHERE order_id = %s", (oid,)))
    return stmts


def is_paused(cfg: GenConfig) -> bool:
    return cfg.pause or os.path.exists(cfg.pause_file)


def _connect(target: str):
    if target == "postgres":
        import psycopg

        dsn = os.environ.get(
            "GEN_PG_DSN", "host=src-postgres port=5432 dbname=shop user=console password=console"
        )
        return psycopg.connect(dsn, autocommit=False)
    if target == "mysql":
        import pymysql

        return pymysql.connect(
            host=os.environ.get("GEN_MYSQL_HOST", "src-mysql"),
            port=int(os.environ.get("GEN_MYSQL_PORT", "3306")),
            user=os.environ.get("GEN_MYSQL_USER", "console"),
            password=os.environ.get("GEN_MYSQL_PASSWORD", "console"),
            database=os.environ.get("GEN_MYSQL_DB", "shop"),
            autocommit=False,
        )
    raise ValueError(f"unknown target {target!r}")


def _next_order_id(conn) -> int:
    cur = conn.cursor()
    cur.execute("SELECT COALESCE(MAX(order_id), 0) FROM orders")
    row = cur.fetchone()
    cur.close()
    return int(row[0]) + 1


def run_tick(conn, rng: random.Random, cfg: GenConfig, tick: int) -> int:
    """Apply one tick in a single transaction. Returns number of statements run."""
    try:
        next_id = max(_next_order_id(conn), SEED_MAX_ORDER_ID + 1)
        stmts = plan_tick(rng, next_id, cfg, tick)
        cur = conn.cursor()
        for sql, params in stmts:
            cur.execute(sql, params)
        cur.close()
        conn.commit()
        return len(stmts)
    except Exception:  # roll back whatever the tick partially applied, then re-raise
        conn.rollback()
        raise


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = GenConfig.from_env()
    rng = random.Random(int(os.environ.get("GEN_SEED", "42")))
    conns: dict[str, object] = {}
    tick = 0
    log.info("src-gen starting targets=%s interval=%ss", ",".join(cfg.targets), cfg.interval)
    while True:
        if is_paused(cfg):
            if tick == 0 or tick % 60 == 0:
                log.info("paused (GEN_PAUSE or %s)", cfg.pause_file)
            tick += 1
            time.sleep(cfg.interval)
            continue
        tick += 1
        for target in cfg.targets:
            try:
                if target not in conns:
                    conns[target] = _connect(target)
                n = run_tick(conns[target], rng, cfg, tick)
                log.info("tick=%d target=%s statements=%d", tick, target, n)
            except Exception as exc:  # noqa: BLE001  # keep the loop alive; reconnect next tick
                log.warning("tick=%d target=%s failed: %s", tick, target, exc)
                conn = conns.pop(target, None)
                if conn is not None:
                    try:
                        conn.close()
                    except Exception as close_exc:  # noqa: BLE001  # best-effort close of a dead connection
                        log.debug("close failed: %s", close_exc)
        time.sleep(cfg.interval)


if __name__ == "__main__":
    sys.exit(main())
