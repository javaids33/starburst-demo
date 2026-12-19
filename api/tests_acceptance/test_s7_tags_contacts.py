"""S7.1 Producer and contact tags on any object (gov_tags, gov_inventory, gov_owner_inference, gov_ai_fill,
gov_coverage, gov_comment_sync).

Wishlist: catalogs, schemas, tables carry owner, producing team, on-call contact, support channel; AI fills gaps.
"""

from __future__ import annotations

import uuid

SCHEMA = "accept_s7"
CAT = "iceberg"
CONTACT_FIELDS = ("owner", "team", "oncall", "support_channel")


def _clear(api, fqn: str) -> None:
    """Reset tags and contacts of an fqn so the test is re-runnable."""
    for t in api.json_ok("GET", f"/api/v1/gov_tags/objects/{fqn}/tags")["items"]:
        api.delete(f"/api/v1/gov_tags/objects/{fqn}/tags", params={"key": t["key"]})
    api.put(f"/api/v1/gov_tags/objects/{fqn}/contacts", json={f: None for f in CONTACT_FIELDS})


def _fresh_table(trino, name: str, ddl_cols: str, rows_sql: str | None = None, user: str = "admin") -> str:
    fqn = f"{CAT}.{SCHEMA}.{name}"
    trino(f"CREATE SCHEMA IF NOT EXISTS {CAT}.{SCHEMA}")
    trino(f"DROP TABLE IF EXISTS {fqn}")
    trino(f"CREATE TABLE {fqn} ({ddl_cols})", user=user)
    if rows_sql:
        trino(f"INSERT INTO {fqn} {rows_sql}", user=user)
    return fqn


def _eff(api, fqn: str) -> dict:
    return api.json_ok("GET", f"/api/v1/gov_tags/objects/{fqn}/effective")


def test_contacts_and_tags_on_catalog_schema_table_column(api, trino, evidence):
    ev = evidence("S7.1")
    schema = f"{CAT}.{SCHEMA}"
    table = _fresh_table(trino, "orders", "id bigint, email varchar, amount double")
    col = f"{table}.email"
    ghost_cat = "accept_s7_cat"  # catalog-level objects are exercised on a private catalog name, not the real one
    for f in (ghost_cat, schema, table, col):
        _clear(api, f)

    ev.step("set owner/team/oncall/support_channel on the catalog and the schema")
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{ghost_cat}/contacts", json={"owner": "cat.owner", "team": "data-eng"})
    sc = api.json_ok("PUT", f"/api/v1/gov_tags/objects/{schema}/contacts", json={
        "owner": "alice.schema", "team": "data-eng", "oncall": "dataeng-oncall@example.com",
        "support_channel": "#accept-s7-help"})
    ev.data("schema_contacts", sc)
    assert sc["owner"] == "alice.schema" or sc.get("owner", {}).get("value") == "alice.schema", sc

    ev.step("table inherits all four contact fields from the schema, with inherited_from")
    eff = _eff(api, table)["contacts"]
    for f in CONTACT_FIELDS:
        assert eff[f]["inherited_from"] == schema, (f, eff)
    assert eff["owner"]["value"] == "alice.schema"
    assert eff["support_channel"]["value"] == "#accept-s7-help"

    ev.step("per-field override on the table; column override beats table")
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{table}/contacts", json={"owner": "bob.table"})
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{col}/contacts", json={"oncall": "pii-pager"})
    eff_t = _eff(api, table)["contacts"]
    assert eff_t["owner"] == {"value": "bob.table", "inherited_from": table}
    assert eff_t["team"]["inherited_from"] == schema
    eff_c = _eff(api, col)["contacts"]
    assert eff_c["owner"]["value"] == "bob.table" and eff_c["owner"]["inherited_from"] == table
    assert eff_c["oncall"] == {"value": "pii-pager", "inherited_from": col}
    assert eff_c["support_channel"]["inherited_from"] == schema

    ev.step("catalog-level contact is inherited by objects below it (store level)")
    eff_g = _eff(api, f"{ghost_cat}.s.t")["contacts"]
    assert eff_g["owner"] == {"value": "cat.owner", "inherited_from": ghost_cat}, eff_g

    ev.step("tags: sensitivity/domain on table, a tag on the column; filter listing by key/value")
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{table}/tags", json={"tags": {"domain": "accept-s7-sales", "tier": "gold"}})
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{col}/tags", json={"key": "sensitivity", "value": "pii"})
    got = {t["key"]: t for t in api.json_ok("GET", f"/api/v1/gov_tags/objects/{table}/tags")["items"]}
    assert got["domain"]["value"] == "accept-s7-sales" and got["tier"]["source"] == "manual"
    listing = api.json_ok("GET", "/api/v1/gov_tags/tags", params={"key": "domain", "value": "accept-s7-sales"})
    assert table in {t["fqn"] for t in listing["items"]}

    ev.step("history records every change with actor")
    hist = api.json_ok("GET", "/api/v1/gov_tags/history", params={"fqn": table})["items"]
    keys = {h["key"] for h in hist}
    assert {"domain", "tier", "contact.owner"} <= keys, hist
    assert all(h["actor"] == "admin" for h in hist)

    ev.step("a non-manual (ai) write never overwrites a manual tag")
    r = api.json_ok("PUT", f"/api/v1/gov_tags/objects/{table}/tags",
                    json={"key": "domain", "value": "ai-guess", "source": "ai", "confidence": 0.9})
    assert "domain" in r["skipped"]
    assert {t["key"]: t["value"] for t in r["items"]}["domain"] == "accept-s7-sales"

    ev.step("invalid fqn -> 422")
    assert api.get("/api/v1/gov_tags/objects/a..b/tags").status_code == 422

    ev.step("delete a tag")
    api.json_ok("DELETE", f"/api/v1/gov_tags/objects/{table}/tags", params={"key": "tier"})
    assert "tier" not in {t["key"] for t in api.json_ok("GET", f"/api/v1/gov_tags/objects/{table}/tags")["items"]}
    for f in (ghost_cat, schema, table, col):
        _clear(api, f)


def test_inventory_lists_objects_and_untagged_filter(api, trino, evidence):
    ev = evidence("S7.1")
    table = _fresh_table(trino, f"inv_{uuid.uuid4().hex[:6]}", "id bigint, secret_note varchar")
    ev.step("refresh the inventory crawler")
    summ = api.json_ok("POST", "/api/v1/gov_inventory/refresh")
    ev.data("refresh_summary", summ)
    objs = api.json_ok("GET", "/api/v1/gov_inventory/objects", params={"q": table, "limit": 50})["items"]
    by = {o["fqn"]: o for o in objs}
    assert by[table]["level"] == "table" and not by[table]["dropped"]
    assert by[f"{table}.id"]["data_type"] == "bigint" and by[f"{table}.secret_note"]["data_type"] == "varchar"

    ev.step("untagged filter contains the table; after setting a contact it disappears")
    un = api.json_ok("GET", "/api/v1/gov_inventory/objects", params={"untagged": True, "q": table})["items"]
    assert table in {o["fqn"] for o in un}
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{table}/contacts", json={"owner": "carol"})
    un2 = api.json_ok("GET", "/api/v1/gov_inventory/objects", params={"untagged": True, "q": table})["items"]
    assert table not in {o["fqn"] for o in un2}

    ev.step("dropping the table flags it dropped on the next refresh")
    trino(f"DROP TABLE {table}")
    api.json_ok("POST", "/api/v1/gov_inventory/refresh")
    by2 = {o["fqn"]: o for o in api.json_ok("GET", "/api/v1/gov_inventory/objects", params={"q": table})["items"]}
    assert by2[table]["dropped"] is True
    _clear(api, table)


def test_owner_inferred_from_writer_and_accepted(api, trino, wait_until, evidence):
    ev = evidence("S7.1")
    writer = "accept_s7_writer"
    table = _fresh_table(trino, f"inferred_{uuid.uuid4().hex[:6]}", "id bigint", "VALUES (1), (2)", user=writer)
    api.json_ok("POST", "/api/v1/gov_inventory/refresh")

    def pending():
        api.json_ok("POST", "/api/v1/gov_owner_inference/run")
        items = api.json_ok("GET", "/api/v1/gov_tags/suggestions", params={"status": "pending"})["items"]
        return [s for s in items if s["fqn"] == table and s["field"] == "contact.owner"]

    sug = wait_until(pending, timeout=90, interval=3, desc="inferred owner suggestion from the writer")[0]
    ev.data("suggestion", sug)
    assert sug["value"] == writer and sug["source"] == "inferred" and sug["confidence"] == 1.0

    ev.step("accept -> owner contact is set with source inferred and visible via effective contacts")
    api.json_ok("POST", f"/api/v1/gov_tags/suggestions/{sug['id']}/accept")
    c = api.json_ok("GET", f"/api/v1/gov_tags/objects/{table}/contacts")
    ev.data("contacts", c)
    assert _eff(api, table)["contacts"]["owner"]["value"] == writer
    assert "inferred" in str(c)
    _clear(api, table)
    trino(f"DROP TABLE IF EXISTS {table}")


def test_ai_fills_gaps_heuristics_and_manual_wins(api, trino, evidence):
    ev = evidence("S7.1")
    table = _fresh_table(trino, "people", "id bigint, email varchar, ssn varchar, city varchar, note varchar")
    _clear(api, table)
    api.json_ok("POST", "/api/v1/gov_inventory/refresh")
    status = api.json_ok("GET", "/api/v1/gov_ai_fill/status")
    ev.data("llm", status["llm"])
    ev.step(f"llm_available={status['llm_available']} (heuristics run regardless)")

    # a manual decision on one column must stay untouched
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{table}.ssn/tags", json={"key": "sensitivity", "value": "restricted"})

    res = api.json_ok("POST", "/api/v1/gov_ai_fill/generate", params={"fqn": table})
    ev.data("generate", res)
    sugs = [s for s in api.json_ok("GET", "/api/v1/gov_tags/suggestions", params={"status": "pending"})["items"]
            if s["fqn"].startswith(table)]
    ev.data("suggestions", sugs)
    by = {s["fqn"]: s for s in sugs if s["source"] == "ai"}
    assert f"{table}.email" in by, sugs
    assert by[f"{table}.email"]["value"] == "pii"
    assert f"{table}.city" not in by and f"{table}.note" not in by

    ev.step("AI never writes tags directly: email has no tag until a human accepts")
    assert not api.json_ok("GET", f"/api/v1/gov_tags/objects/{table}.email/tags")["items"]
    ev.step("manual ssn=restricted untouched")
    ssn = {t["key"]: t for t in api.json_ok("GET", f"/api/v1/gov_tags/objects/{table}.ssn/tags")["items"]}
    assert ssn["sensitivity"]["value"] == "restricted" and ssn["sensitivity"]["source"] == "manual"

    ev.step("accept the suggestion -> tag applied with source ai")
    api.json_ok("POST", f"/api/v1/gov_tags/suggestions/{by[f'{table}.email']['id']}/accept")
    em = {t["key"]: t for t in api.json_ok("GET", f"/api/v1/gov_tags/objects/{table}.email/tags")["items"]}
    assert em["sensitivity"]["value"] == "pii" and em["sensitivity"]["source"] == "ai"
    _clear(api, f"{table}.ssn")
    _clear(api, f"{table}.email")
    if not status["llm_available"]:
        ev.step("LLM-written descriptions not exercised: no LLM provider configured on this stack")


def test_coverage_summary_gaps_and_fill(api, trino, evidence):
    ev = evidence("S7.1")
    table = _fresh_table(trino, "cov", "id bigint, phone varchar", "VALUES (1, '555')", user="accept_s7_writer")
    _clear(api, table)
    api.json_ok("POST", "/api/v1/gov_inventory/refresh")
    schema = f"{CAT}.{SCHEMA}"

    def row():
        s = api.json_ok("GET", "/api/v1/gov_coverage/summary", params={"catalog": CAT})
        ev.data("summary_keys", list(s))
        return s

    s0 = row()
    gaps0 = api.json_ok("GET", "/api/v1/gov_coverage/gaps", params={"missing": "owner", "schema": schema, "limit": 500})
    assert table in {g["fqn"] for g in gaps0["items"]}, gaps0["items"][:3]

    ev.step("set an owner on the table: it leaves the owner gap list, others stay")
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{table}/contacts", json={"owner": "dana"})
    gaps1 = api.json_ok("GET", "/api/v1/gov_coverage/gaps", params={"missing": "owner", "schema": schema, "limit": 500})
    assert table not in {g["fqn"] for g in gaps1["items"]}
    assert gaps1["total"] == gaps0["total"] - 1
    team_gaps = api.json_ok("GET", "/api/v1/gov_coverage/gaps", params={"missing": "team", "schema": schema, "limit": 500})
    assert table in {g["fqn"] for g in team_gaps["items"]}
    s1 = row()
    ev.data("summary_before", s0)
    ev.data("summary_after", s1)
    assert s0 != s1, "coverage summary did not change after setting an owner"

    ev.step("bulk fill gaps runs owner inference and AI fill")
    fill = api.json_ok("POST", "/api/v1/gov_coverage/gaps/fill", json={"fqns": [table]})
    ev.data("fill", fill)
    assert fill["features"]["gov_owner_inference"]["status"] == "ran"
    assert fill["features"]["gov_ai_fill"]["status"] == "ran"
    assert fill["features"]["gov_ai_fill"]["results"][0]["status"] == "ok"
    _clear(api, table)


def test_comment_sync_exports_and_imports_tags(api, trino, wait_until, evidence):
    ev = evidence("S7.1")
    table = _fresh_table(trino, "commented", "id bigint, note varchar")
    _clear(api, table)

    def comment() -> str | None:
        r = trino("SELECT comment FROM system.metadata.table_comments WHERE catalog_name = 'iceberg' "
                  "AND schema_name = 'accept_s7' AND table_name = 'commented'")
        return r["rows"][0][0] if r["rows"] else None

    ev.step("human comment first, then enable sync for the table and set owner/team")
    trino(f"COMMENT ON TABLE {table} IS 'Human description [console:{{\"last_refreshed\":\"2026-01-01T00:00:00Z\"}}]'")
    api.json_ok("PUT", "/api/v1/gov_comment_sync/settings", json={"enabled": True, "fqn": table})
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{table}/contacts", json={"owner": "erin", "team": "data-eng"})
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{table}/tags", json={"key": "sensitivity", "value": "internal"})
    api.json_ok("POST", "/api/v1/gov_comment_sync/sync", json={"fqn": table})

    c = wait_until(lambda: (cm := comment()) and '"owner":"erin"' in cm and cm, timeout=90, interval=3,
                   desc="owner tail visible in the Trino table comment")
    ev.data("comment", c)
    assert c.startswith("Human description")
    assert '"team":"data-eng"' in c and '"sensitivity":"internal"' in c
    assert '"last_refreshed":"2026-01-01T00:00:00Z"' in c, "pre-existing tail key was clobbered"

    ev.step("a second sync is a no-op (comment unchanged)")
    api.json_ok("POST", "/api/v1/gov_comment_sync/sync", json={"fqn": table})
    assert comment() == c

    ev.step("external edit of the tail in Trino is imported as a tag/contact (source imported)")
    ext = c.replace('"oncall"', '"oncall"')
    ext = ext.replace('"owner":"erin"', '"owner":"erin","support_channel":"#ext-help"')
    trino(f"COMMENT ON TABLE {table} IS '{ext.replace(chr(39), chr(39) * 2)}'")
    api.json_ok("POST", "/api/v1/gov_comment_sync/sync", json={"fqn": table})
    eff = wait_until(lambda: (e := _eff(api, table)["contacts"]).get("support_channel") and e, timeout=60,
                     interval=3, desc="imported support_channel contact")
    assert eff["support_channel"]["value"] == "#ext-help"
    api.json_ok("PUT", "/api/v1/gov_comment_sync/settings", json={"enabled": False, "fqn": table})
    _clear(api, table)
