"""Migration helpers that need no database."""

from __future__ import annotations

from console_api.core import migrations


def test_rewrite_schemas():
    sql = (
        "CREATE SCHEMA IF NOT EXISTS console;\nCREATE TABLE console.x (src text DEFAULT 'console-internal');\n"
        "CREATE VIEW console_public.console_freshness AS SELECT * FROM console . x;\n"
        "GRANT USAGE ON SCHEMA console_public TO r; -- console rules"
    )
    out = migrations.rewrite_schemas(sql, "s1", "s1_public")
    assert "CREATE SCHEMA IF NOT EXISTS s1;" in out
    assert "CREATE TABLE s1.x (src text DEFAULT 'console-internal')" in out
    assert "CREATE VIEW s1_public.console_freshness AS SELECT * FROM s1 . x" in out
    assert "ON SCHEMA s1_public TO r; -- console rules" in out
    assert migrations.rewrite_schemas(sql, "console", "console_public") == sql


def test_checksum_normalises_line_endings_and_list_files(tmp_path):
    crlf = "a" + chr(13) + chr(10) + "b" + chr(10)
    lf = "a" + chr(10) + "b" + chr(10)
    assert migrations.checksum(crlf) == migrations.checksum(lf)
    assert migrations.checksum("a") != migrations.checksum("b")
    for name in ("010_b.sql", "001_a.sql", "notes.txt", "bad.sql", "002_c.sql"):
        (tmp_path / name).write_text("SELECT 1;", encoding="utf-8")
    assert [p.name for p in migrations.list_files(tmp_path)] == ["001_a.sql", "002_c.sql", "010_b.sql"]
    assert migrations.list_files(tmp_path / "missing") == [] and migrations.list_files(None) == []


def test_core_migration_dir_ships_000():
    assert (migrations.CORE_DIR / "000_core.sql").is_file()
