"""Postgres-backed tests (need STARKEY_TEST_DATABASE_URL; skipped otherwise).

STARKEY_TEST_DATABASE_URL=postgresql://starkey:starkey@localhost:5433/starkey STARKEY_TEST_TASK=api_core pytest
"""

from __future__ import annotations

import os
import secrets
import shutil
from pathlib import Path

import psycopg
import pytest
from psycopg import errors
from psycopg.conninfo import make_conninfo

from starkey_api.core import migrations
from starkey_api.core.db import Db, Jsonb
from starkey_api.core.settings import Settings
from starkey_api.main import create_app
from starkey_api.testing import make_ctx, temp_db
from starkey_api.testing.db import drop_schemas

URL = os.environ.get("STARKEY_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="STARKEY_TEST_DATABASE_URL not set")


async def _boot(pkg: str, db: Db):
    """One app 'process' start+stop against the same schema (simulates a restart)."""
    app = create_app(ctx=make_ctx(db=db, trino=None), package=pkg, start_workers=False)
    async with app.router.lifespan_context(app):
        return {k: (v.status, v.error) for k, v in app.state.features.items()}


ZETA_SQL = """
CREATE TABLE zeta_log (seq serial PRIMARY KEY, who text NOT NULL);
INSERT INTO zeta_log (who) VALUES ('zeta');
"""
ALPHA_SQL = """
-- fails unless zeta (which alpha requires) migrated first
INSERT INTO zeta_log (who) VALUES ('alpha');
CREATE TABLE alpha_things (id int PRIMARY KEY, note text DEFAULT '100% literal');
"""


async def test_pg_db_fixture_runs_core(pg_db):
    assert pg_db.schema.startswith("test_")
    assert await pg_db.fetchval("SELECT current_schema()") == pg_db.schema
    rows = await pg_db.fetch("SELECT feature_id, filename FROM core_schema_migrations ORDER BY 1, 2")
    assert {"feature_id": "core", "filename": "000_core.sql"} in rows


async def test_db_methods_and_transaction(pg_db):
    await pg_db.execute("CREATE TABLE t_db (id int PRIMARY KEY, doc jsonb, pct text)")
    assert await pg_db.execute("INSERT INTO t_db VALUES (%s, %s, '5%%')", 1, Jsonb({"a": [1, 2]})) == 1
    n = await pg_db.executemany("INSERT INTO t_db (id) VALUES (%s)", [(2,), (3,)])
    assert n >= 1
    assert await pg_db.fetchval("SELECT count(*) FROM t_db") == 3
    row = await pg_db.fetchrow("SELECT * FROM t_db WHERE id = %s", 1)
    assert row == {"id": 1, "doc": {"a": [1, 2]}, "pct": "5%"}
    assert await pg_db.fetchrow("SELECT * FROM t_db WHERE id = -1") is None
    assert [r["id"] for r in await pg_db.fetch("SELECT id FROM t_db ORDER BY id")] == [1, 2, 3]
    with pytest.raises(RuntimeError):
        async with pg_db.transaction() as tx:
            await tx.execute("DELETE FROM t_db")
            assert await tx.fetchval("SELECT count(*) FROM t_db") == 0
            raise RuntimeError("rollback")
    assert await pg_db.fetchval("SELECT count(*) FROM t_db") == 3
    assert await pg_db.ping()


async def test_migrations_once_across_restarts_topo_and_checksum(feature_pkg, tmp_path):
    pkg = feature_pkg(
        {
            "zeta": "FEATURE = Feature(id='zeta', title='Z', router=APIRouter(), migrations_dir=MIG)\n",
            # alpha sorts first but requires zeta: must migrate after it
            "alpha": "FEATURE = Feature(id='alpha', title='A', migrations_dir=MIG, requires=['zeta'])\n",
            "other": "FEATURE = Feature(id='other', title='O', migrations_dir=MIG)\n",
        },
        migrations={
            "zeta": {"001_init.sql": ZETA_SQL},
            "alpha": {"001_init.sql": ALPHA_SQL},
            "other": {"001_init.sql": "CREATE TABLE other_x (id int);\n"},
        },
    )
    async with temp_db(url=URL) as db:
        for _ in range(3):  # three "restarts"
            states = await _boot(pkg, db)
            assert states == {"alpha": ("ok", None), "other": ("ok", None), "zeta": ("ok", None)}
        assert [r["who"] for r in await db.fetch("SELECT who FROM zeta_log ORDER BY seq")] == ["zeta", "alpha"]
        ledger = await db.fetch(
            "SELECT feature_id, filename FROM core_schema_migrations WHERE feature_id <> 'core' ORDER BY applied_at"
        )
        assert [r["feature_id"] for r in ledger] == ["other", "zeta", "alpha"]

        # a new migration file is applied once
        root = Path(__import__(pkg).__file__).parent
        (root / "zeta" / "migrations" / "002_more.sql").write_text(
            "INSERT INTO zeta_log (who) VALUES ('zeta2');\n", encoding="utf-8"
        )
        await _boot(pkg, db)
        await _boot(pkg, db)
        assert await db.fetchval("SELECT count(*) FROM zeta_log WHERE who = 'zeta2'") == 1

        # editing an applied file fails only that feature (and features requiring it)
        (root / "other" / "migrations" / "001_init.sql").write_text(
            "CREATE TABLE other_x (id bigint);\n", encoding="utf-8"
        )
        states = await _boot(pkg, db)
        assert states["other"][0] == "failed" and "edited after it was applied" in states["other"][1]
        assert states["zeta"] == ("ok", None) and states["alpha"] == ("ok", None)

        (root / "zeta" / "migrations" / "001_init.sql").write_text(ZETA_SQL + "-- edited\n", encoding="utf-8")
        states = await _boot(pkg, db)
        assert states["zeta"][0] == "failed"
        assert states["alpha"] == ("failed", "missing dependency: zeta")

        # CRLF checkouts do not change checksums
        (root / "zeta" / "migrations" / "001_init.sql").write_bytes(
            __import__("textwrap").dedent(ZETA_SQL).replace("\n", "\r\n").encode()
        )
        states = await _boot(pkg, db)
        assert states["zeta"] == ("ok", None) and states["alpha"] == ("ok", None)


async def test_failing_migration_rolls_back_and_fails_feature(feature_pkg):
    pkg = feature_pkg(
        {
            "badmig": "FEATURE = Feature(id='badmig', title='B', migrations_dir=MIG)\n",
            "fine": "FEATURE = Feature(id='fine', title='F', migrations_dir=MIG)\n",
        },
        migrations={
            "badmig": {"001_x.sql": "CREATE TABLE badmig_t (id int);\nSELECT * FROM no_such_table;\n"},
            "fine": {"001_x.sql": "CREATE TABLE fine_t (id int);\n"},
        },
    )
    async with temp_db(url=URL) as db:
        states = await _boot(pkg, db)
        assert states["badmig"][0] == "failed" and "migrations failed" in states["badmig"][1]
        assert states["fine"] == ("ok", None)
        assert await db.fetchval("SELECT to_regclass('badmig_t')") is None  # rolled back
        assert await db.fetchval("SELECT count(*) FROM core_schema_migrations WHERE feature_id = 'badmig'") == 0


async def test_core_checksum_mismatch_aborts(tmp_path):
    async with temp_db(url=URL) as db:
        core_copy = tmp_path / "core_migs"
        shutil.copytree(migrations.CORE_DIR, core_copy)
        assert (await migrations.run_core(db, core_copy)).applied == []
        p = core_copy / "000_core.sql"
        p.write_text(p.read_text(encoding="utf-8") + "\n-- edited\n", encoding="utf-8")
        with pytest.raises(migrations.ChecksumMismatch):
            await migrations.run_core(db, core_copy)


async def test_trino_reader_sees_public_views_only():
    role = f"test_api_core_reader_{secrets.token_hex(3)}"
    password = secrets.token_hex(8)
    settings = Settings(database_url=URL, trino_reader_role=role, trino_reader_password=password)
    try:
        async with temp_db(url=URL) as db:
            await migrations.ensure_trino_reader(db, settings)
            await migrations.ensure_trino_reader(db, settings)  # idempotent (ALTER path)
            await db.execute("CREATE TABLE catalogs_admin_secrets (k text, v text)")
            await db.execute("INSERT INTO catalogs_admin_secrets VALUES ('pw', 'hunter2')")
            await db.execute(
                f"CREATE VIEW {db.public_schema}.starkey_freshness AS SELECT 'iceberg.demo.t'::text AS fqn, 1 AS n"
            )
            await db.execute(
                f"CREATE VIEW {db.public_schema}.starkey_leak AS SELECT k FROM {db.schema}.catalogs_admin_secrets"
            )
            reader_url = make_conninfo(URL, user=role, password=password)
            async with await psycopg.AsyncConnection.connect(reader_url, autocommit=True) as conn:
                cur = await conn.execute(f"SELECT fqn, n FROM {db.public_schema}.starkey_freshness")
                assert await cur.fetchall() == [("iceberg.demo.t", 1)]
                # a public view over a feature table runs with the owner's rights (that's the publishing model)
                cur = await conn.execute(f"SELECT k FROM {db.public_schema}.starkey_leak")
                assert await cur.fetchall() == [("pw",)]
                with pytest.raises(errors.InsufficientPrivilege):
                    await conn.execute(f"SELECT * FROM {db.schema}.catalogs_admin_secrets")
                with pytest.raises(errors.InsufficientPrivilege):
                    await conn.execute(f"SELECT * FROM {db.schema}.core_schema_migrations")
    finally:
        async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
            await conn.execute(f'DROP OWNED BY "{role}"')
            await conn.execute(f'DROP ROLE IF EXISTS "{role}"')


async def test_real_startup_path_against_postgres(feature_pkg):
    """ctx=None: the lifespan opens the pool, ensures the reader role, runs core migrations, loads features."""
    import httpx

    schema = f"test_api_core_boot_{secrets.token_hex(3)}"
    role = f"test_api_core_reader_{secrets.token_hex(3)}"
    settings = Settings(database_url=URL, db_schema=schema, trino_reader_role=role, db_connect_timeout_s=10)
    pkg = feature_pkg(
        {
            "hello": "router = APIRouter()\n@router.get('')\nasync def r():\n    return {'hi': 1}\n"
            "FEATURE = Feature(id='hello', title='Hello', router=router, migrations_dir=MIG)\n"
        },
        migrations={
            "hello": {
                "001_init.sql": "CREATE TABLE hello_t (id int);\n"
                "CREATE VIEW starkey_public.starkey_hello AS SELECT 1 AS one;\n"
            }
        },
    )
    try:
        app = create_app(settings=settings, package=pkg, start_workers=False)
        async with app.router.lifespan_context(app):
            ctx = app.state.ctx
            assert ctx.db.schema == schema and ctx.db.public_schema == f"{schema}_public"
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                h = (await c.get("/api/v1/health")).json()
                assert h["db"] == "ok" and h["features"] == {"ok": 1, "failed": 0}
                assert (await c.get("/api/v1/hello/")).json() == {"hi": 1}
            assert await ctx.db.fetchval(f"SELECT one FROM {schema}_public.starkey_hello") == 1
            assert await ctx.db.fetchval("SELECT to_regclass('hello_t')::text") == "hello_t"
    finally:
        await drop_schemas(URL, f"{schema}_public", schema)
        async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
            await conn.execute(f'DROP OWNED BY "{role}"')
            await conn.execute(f'DROP ROLE IF EXISTS "{role}"')
