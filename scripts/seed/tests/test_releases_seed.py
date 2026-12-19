from datetime import UTC, datetime

import releases


def test_tomorrow_6utc():
    assert releases.tomorrow_6utc(datetime(2026, 12, 19, 22, 30, tzinfo=UTC)) == datetime(2026, 12, 20, 6, 0, tzinfo=UTC)
    assert releases.tomorrow_6utc(datetime(2026, 12, 31, 1, 0, tzinfo=UTC)) == datetime(2027, 1, 1, 6, 0, tzinfo=UTC)


def test_statements():
    assert releases.add_column_sql("iceberg.s.t", "c") == 'ALTER TABLE iceberg.s.t ADD COLUMN IF NOT EXISTS "c" varchar'
    sql = releases.replace_view_sql("iceberg.s.v", "SELECT a FROM t;\n")
    assert sql.startswith("CREATE OR REPLACE VIEW iceberg.s.v AS\nSELECT t.*, CURRENT_DATE AS as_of")
    assert "SELECT a FROM t\n) t" in sql
