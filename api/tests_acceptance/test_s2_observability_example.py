"""S2.2 "Last refreshed" on every MV and table: harness example.

Writes to a fresh Iceberg table and proves the write is visible as 'last refreshed' through the freshness API
(GET /api/v1/freshness/{c}/{s}/{t} and the list endpoint) and through SQL any Trino client can run
(postgres.console_public.console_freshness). TOP2 maps to S2.2, so the evidence is filed under both.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

MAX_AGE = timedelta(minutes=5)
CLOCK_SKEW = timedelta(seconds=120)  # host vs container clocks


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def test_last_refreshed_after_write(api, trino, wait_until, evidence, names):
    ev = evidence("S2.2", "TOP2")
    n = names("s2")
    table = n.obj("last_refreshed")
    fqn = f"iceberg.{n.schema}.{table}"

    ev.step(f"create schema iceberg.{n.schema} and table {fqn} (left in place for the UI)")
    trino(f"CREATE SCHEMA IF NOT EXISTS iceberg.{n.schema}")
    trino(f"CREATE TABLE IF NOT EXISTS {fqn} (id bigint, note varchar, written_at timestamp(6) with time zone)")

    before = datetime.now(UTC)
    ins = trino(
        f"INSERT INTO {fqn} "
        "SELECT CAST(to_unixtime(current_timestamp) * 1000 AS bigint), 'acceptance S2.2', current_timestamp",
        user="accept_s2_writer",
    )
    assert ins["state"] == "FINISHED", ins
    ev.step(f"inserted 1 row as accept_s2_writer, trino query {ins['query_id']}")
    ev.data("insert_query_id", ins["query_id"])

    def fresh():
        r = api.get(f"/api/v1/freshness/iceberg/{n.schema}/{table}")
        if r.status_code != 200:
            return None
        rec = r.json()
        return rec if rec.get("last_query_id") == ins["query_id"] else None

    rec = wait_until(fresh, timeout=90, interval=2, desc="freshness to record the insert (event feeder)")
    changed = _ts(rec["last_data_change_at"])
    ev.step(f"freshness API: last_data_change_at={rec['last_data_change_at']} source={rec['source']} "
            f"last_writer={rec['last_writer']} age_minutes={rec['age_minutes']:.2f}")
    ev.data("freshness_record", rec)
    assert rec["fqn"] == fqn and rec["kind"] == "table" and not rec["dropped"]
    assert rec["source"] == "event"
    assert rec["last_writer"] == "accept_s2_writer"
    assert before - CLOCK_SKEW <= changed <= datetime.now(UTC) + CLOCK_SKEW
    assert rec["age_minutes"] < MAX_AGE.total_seconds() / 60

    listing = api.json_ok("GET", "/api/v1/freshness", params={"catalog": "iceberg", "schema": n.schema})
    assert fqn in {i["fqn"] for i in listing["items"]}, listing
    ev.step(f"freshness list for iceberg.{n.schema}: {listing['total']} table(s), includes {table}")

    sql = (
        "SELECT catalog_name, schema_name, table_name, kind, CAST(last_refreshed_at AS varchar) AS last_refreshed_at, "
        "age_minutes, last_writer, last_query_id FROM postgres.console_public.console_freshness "
        f"WHERE catalog_name = 'iceberg' AND schema_name = '{n.schema}' AND table_name = '{table}'"
    )
    view = trino(sql, user="accept_s2_consumer", source="console-acceptance-consumer")
    assert len(view["rows"]) == 1, view
    row = dict(zip([c["name"] for c in view["columns"]], view["rows"][0], strict=True))
    ev.step(f"consumer SQL on postgres.console_public.console_freshness: {row}")
    ev.data("console_freshness_row", row)
    assert row["last_query_id"] == ins["query_id"]
    assert row["age_minutes"] < MAX_AGE.total_seconds() / 60
