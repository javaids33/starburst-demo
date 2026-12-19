"""S7.3 Track sensitive data after it is read (gov_sensitive_reads, gov_tag_propagation, gov_audience_flagging,
impact_analysis consumer registry).

Wishlist: log/report which client tools and service accounts read sensitive-tagged columns and how many rows;
ideally flag when tagged data feeds a broader-audience dashboard or app.

Identity note: the stack runs auth_mode=header (self-asserted X-Console-User), so identity here is only as
trustworthy as the header; the tests assert the platform records what Trino saw as the query user.
"""

from __future__ import annotations

import uuid

import pytest

CAT, SCHEMA = "iceberg", "accept_s7_sens"
CONTACT_FIELDS = ("owner", "team", "oncall", "support_channel")


def _new_table(trino, api, suffix: str, cols: str, rows: str):
    t = f"{CAT}.{SCHEMA}.{suffix}_{uuid.uuid4().hex[:6]}"
    trino(f"CREATE SCHEMA IF NOT EXISTS {CAT}.{SCHEMA}")
    trino(f"CREATE TABLE {t} ({cols})")
    trino(f"INSERT INTO {t} {rows}", user="accept_s7_etl", source="accept-s7-etl")
    return t


def _reads(api, **params):
    return api.json_ok("GET", "/api/v1/gov_sensitive_reads/reads", params={"limit": 200, **params})["items"]


def _tag(api, fqn: str, value: str = "pii") -> None:
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{fqn}/tags", json={"key": "sensitivity", "value": value})


@pytest.fixture
def rules(api):
    """Client rules mapping our own sources to named tools, removed afterwards."""
    made = []
    for pat, tool in (("accept-s7-dashboard", "accept_s7_dashboard"), ("accept-s7-notebook", "accept_s7_notebook")):
        made.append(api.json_ok("POST", "/api/v1/gov_sensitive_reads/client-rules",
                                json={"field": "source", "pattern": pat, "tool_name": tool})["id"])
    yield
    for i in made:
        api.delete(f"/api/v1/gov_sensitive_reads/client-rules/{i}")


def test_sensitive_reads_logged_by_user_tool_and_rows(api, trino, wait_until, evidence, rules):
    ev = evidence("S7.3")
    t = _new_table(trino, api, "people", "id bigint, email varchar, city varchar",
                   "VALUES (1,'a@x.io','Oslo'),(2,'b@x.io','Rome'),(3,'c@x.io','Bern'),(4,'d@x.io','Kyiv'),(5,'e@x.io','Riga')")
    ev.step("tag people.email as pii (column level)")
    _tag(api, f"{t}.email")

    ev.step("a notebook service account reads email (5 rows); a dashboard account reads a LIMIT 2; a third reads city only")
    q_nb = trino(f"SELECT email FROM {t}", user="accept_s7_svc_nb", source="accept-s7-notebook")
    q_db = trino(f"SELECT id, email FROM {t} LIMIT 2", user="accept_s7_svc_bi", source="accept-s7-dashboard")
    q_city = trino(f"SELECT city FROM {t}", user="accept_s7_svc_nb", source="accept-s7-notebook")

    def logged():
        rs = _reads(api, fqn=t)
        got = {r["query_id"]: r for r in rs}
        return got if q_nb["query_id"] in got and q_db["query_id"] in got else None

    got = wait_until(logged, timeout=60, interval=2, desc="sensitive reads for both queries")
    ev.data("reads", list(got.values()))
    nb, db = got[q_nb["query_id"]], got[q_db["query_id"]]
    assert (nb["user_name"], nb["tool"], nb["column_name"], nb["sensitivity"]) == (
        "accept_s7_svc_nb", "accept_s7_notebook", "email", "pii")
    assert nb["rows_read"] == 5
    assert (db["user_name"], db["tool"], db["column_name"]) == ("accept_s7_svc_bi", "accept_s7_dashboard", "email")
    assert db["rows_read"] is not None and db["rows_read"] >= 2
    assert q_city["query_id"] not in got, "reading a non-sensitive column must not be logged"
    assert {r["column_name"] for r in got.values()} == {"email"}

    ev.step("idempotent: re-ingest (backfill) does not duplicate rows")
    before = len(_reads(api, fqn=t))
    api.json_ok("POST", "/api/v1/gov_sensitive_reads/backfill", params={"fqn": t, "days": 1})
    assert len(_reads(api, fqn=t)) == before

    ev.step("report: summary by tool, by user, by column with row counts")
    by_tool = {i["key"]: i for i in api.json_ok("GET", "/api/v1/gov_sensitive_reads/summary",
                                                params={"group_by": "tool", "fqn": t})["items"]}
    assert by_tool["accept_s7_notebook"]["rows_read"] == 5 and by_tool["accept_s7_dashboard"]["reads"] == 1
    by_user = {i["key"]: i for i in api.json_ok("GET", "/api/v1/gov_sensitive_reads/summary",
                                                params={"group_by": "user", "fqn": t})["items"]}
    assert set(by_user) == {"accept_s7_svc_nb", "accept_s7_svc_bi"}
    ev.data("by_user", by_user)
    by_col = api.json_ok("GET", "/api/v1/gov_sensitive_reads/summary", params={"group_by": "column", "fqn": t})
    assert [i["key"] for i in by_col["items"]] == [f"{t}.email"]
    assert by_col["totals"]["reads"] == 2 and by_col["totals"]["users"] == 2

    ev.step("tagging AFTER the fact: tag city later, history is found by the tag.changed backfill")
    _tag(api, f"{t}.city", "internal")
    found = wait_until(lambda: q_city["query_id"] in {r["query_id"] for r in _reads(api, fqn=t)},
                       timeout=60, interval=2, desc="historic read of newly tagged column")
    assert found


def test_reads_through_a_view_are_attributed_to_the_base_sensitive_column(api, trino, wait_until, evidence, rules):
    ev = evidence("S7.3")
    base = _new_table(trino, api, "basepii", "id bigint, ssn varchar", "VALUES (1,'111'),(2,'222'),(3,'333')")
    _tag(api, f"{base}.ssn", "restricted")
    view = f"{CAT}.{SCHEMA}.v_{uuid.uuid4().hex[:6]}"
    ev.step("a view over the sensitive column; reader queries only the view")
    trino(f"CREATE VIEW {view} AS SELECT id, ssn AS social FROM {base}")
    q = trino(f"SELECT social FROM {view}", user="accept_s7_svc_bi", source="accept-s7-dashboard")

    def row():
        return [r for r in _reads(api, user="accept_s7_svc_bi") if r["query_id"] == q["query_id"]]

    rs = wait_until(row, timeout=60, interval=2, desc="read via view logged against sensitive base column")
    ev.data("reads", rs)
    assert rs[0]["column_name"] == "ssn" and rs[0]["fqn"] == base and rs[0]["sensitivity"] == "restricted"
    assert rs[0]["rows_read"] == 3
    trino(f"DROP VIEW IF EXISTS {view}")


def test_tag_propagates_downstream_so_derived_reads_are_tracked(api, trino, wait_until, evidence, rules):
    ev = evidence("S7.3")
    src = _new_table(trino, api, "src", "id bigint, email varchar", "VALUES (1,'a'),(2,'b'),(3,'c')")
    _tag(api, f"{src}.email")
    derived = f"{CAT}.{SCHEMA}.derived_{uuid.uuid4().hex[:6]}"
    agg = f"{CAT}.{SCHEMA}.agg_{uuid.uuid4().hex[:6]}"
    ev.step("CTAS a passthrough copy; a view that aggregates the sensitive column")
    trino(f"CREATE TABLE {derived} AS SELECT id, email AS contact FROM {src}", user="accept_s7_etl", source="accept-s7-etl")
    trino(f"CREATE VIEW {agg} AS SELECT count(email) AS n_emails FROM {src}", user="accept_s7_etl", source="accept-s7-etl")
    api.json_ok("POST", "/api/v1/lineage/rescan")

    def propagated():
        api.json_ok("POST", "/api/v1/gov_tag_propagation/run")
        tags = {t["key"]: t for t in api.json_ok("GET", f"/api/v1/gov_tags/objects/{derived}.contact/tags")["items"]}
        return tags.get("sensitivity")

    tag = wait_until(propagated, timeout=90, interval=3, desc="propagated sensitivity on the derived column")
    ev.data("propagated_tag", tag)
    assert tag["value"] == "pii" and tag["source"] == "propagated"
    prov = api.json_ok("GET", "/api/v1/gov_tag_propagation/provenance", params={"fqn": f"{derived}.contact"})["items"]
    assert prov and prov[0]["origin_fqn"] == f"{src}.email" and prov[0]["transform"] in ("passthrough", "cast")

    ev.step("aggregate becomes a derived-review suggestion, not an automatic tag")
    sugs = wait_until(
        lambda: [s for s in api.json_ok("GET", "/api/v1/gov_tags/suggestions", params={"status": "pending"})["items"]
                 if s["fqn"] == f"{agg}.n_emails"], timeout=60, interval=3, desc="derived-review suggestion")
    ev.data("suggestion", sugs[0])
    assert sugs[0]["source"] == "derived-review"
    assert not api.json_ok("GET", f"/api/v1/gov_tags/objects/{agg}.n_emails/tags")["items"]

    ev.step("reading the derived table is tracked as a sensitive read")
    q = trino(f"SELECT contact FROM {derived}", user="accept_s7_svc_nb", source="accept-s7-notebook")
    wait_until(lambda: [r for r in _reads(api, fqn=derived) if r["query_id"] == q["query_id"]],
               timeout=60, interval=2, desc="read of propagated-sensitive column logged")

    ev.step("removing the origin tag removes the propagated tag")
    api.json_ok("DELETE", f"/api/v1/gov_tags/objects/{src}.email/tags", params={"key": "sensitivity"})

    def gone():
        api.json_ok("POST", "/api/v1/gov_tag_propagation/run")
        return not api.json_ok("GET", f"/api/v1/gov_tags/objects/{derived}.contact/tags")["items"]

    wait_until(gone, timeout=90, interval=3, desc="propagated tag removed with its origin")


def test_aggregate_ctas_of_sensitive_column_is_not_auto_tagged(api, trino, wait_until, evidence, rules):
    """Spec (gov_tag_propagation): aggregate/derived -> suggestion 'derived-review', never an automatic tag.
    A count() over a pii column carries no personal data, so tagging it pii outright is wrong."""
    ev = evidence("S7.3")
    src = _new_table(trino, api, "srcagg", "id bigint, email varchar", "VALUES (1,'a'),(2,'b')")
    _tag(api, f"{src}.email")
    agg = f"{CAT}.{SCHEMA}.ctas_agg_{uuid.uuid4().hex[:6]}"
    trino(f"CREATE TABLE {agg} AS SELECT count(email) AS n_emails FROM {src}", user="accept_s7_etl", source="accept-s7-etl")

    def settled():
        api.json_ok("POST", "/api/v1/gov_tag_propagation/run")
        edges = api.json_ok("GET", "/api/v1/lineage/columns", params={"fqn": agg})["upstream"]
        return edges

    edges = wait_until(settled, timeout=60, interval=3, desc="column lineage for the CTAS aggregate")
    ev.data("lineage_edges", edges)
    tags = api.json_ok("GET", f"/api/v1/gov_tags/objects/{agg}.n_emails/tags")["items"]
    sugs = [s for s in api.json_ok("GET", "/api/v1/gov_tags/suggestions", params={"status": "pending"})["items"]
            if s["fqn"] == f"{agg}.n_emails" and s["source"] == "derived-review"]
    ev.data("tags", tags)
    ev.data("suggestions", sugs)
    assert edges[0]["transform"] == "aggregate", f"lineage labels count(email) as {edges[0]['transform']!r}"
    assert not tags, f"aggregate column was auto-tagged: {tags}"
    assert sugs, "no derived-review suggestion for the aggregate column"


def test_broader_audience_consumer_is_flagged(api, trino, wait_until, evidence, rules):
    ev = evidence("S7.3")
    t = _new_table(trino, api, "aud", "id bigint, email varchar", "VALUES (1,'a'),(2,'b')")
    _tag(api, f"{t}.email", "pii")
    ev.step("register an org-wide dashboard and a team-scoped app as consumers (manual consumer registry)")
    consumers = {c["name"]: c for c in api.json_ok("GET", "/api/v1/impact_analysis/consumers")["items"]}
    ids = []
    for name, src, scope, size in (("accept_s7_org_dash", "accept-s7-dashboard", "org", 900),
                                   ("accept_s7_team_app", "accept-s7-teamapp", "team", 5)):
        if name in consumers:
            api.delete(f"/api/v1/impact_analysis/consumers/{consumers[name]['id']}")
        ids.append(api.json_ok("POST", "/api/v1/impact_analysis/consumers", json={
            "name": name, "kind": "dashboard" if scope == "org" else "app", "match_source": f"^{src}$",
            "audience_scope": scope, "audience_size": size, "owner": "accept_s7_owner"})["id"])
    try:
        pol = {p["sensitivity"]: p["max_audience_scope"] for p in api.json_ok("GET", "/api/v1/gov_audience_flagging/policy")["items"]}
        ev.data("policy", pol)
        assert pol["pii"] == "team"

        ev.step("both consumers read the pii column")
        trino(f"SELECT email FROM {t}", user="accept_s7_svc_bi", source="accept-s7-dashboard")
        trino(f"SELECT email FROM {t}", user="accept_s7_svc_app", source="accept-s7-teamapp")

        def flags():
            return [f for f in api.json_ok("GET", "/api/v1/gov_audience_flagging/flags")["items"] if f["fqn"] == t]

        fl = wait_until(flags, timeout=150, interval=5, desc="audience flag for the org-scope consumer")
        ev.data("flags", fl)
        assert {f["consumer_label"] for f in fl} == {"accept_s7_org_dash"}, fl
        f = fl[0]
        assert f["column_name"] == "email" and f["sensitivity"] == "pii" and f["status"] == "open"
        assert "org" in f["reason"] and "team" in f["reason"]

        ev.step("an incident of kind sensitive_exposure was opened for the flag")
        inc = api.json_ok("GET", "/api/v1/incidents", params={"kind": "sensitive_exposure", "fqn": t})["items"]
        assert len(inc) == 1 and inc[0]["detail"]["flag_id"] == f["id"], inc

        ev.step("waive sticks across further reads and does not re-open or duplicate")
        w = api.json_ok("POST", f"/api/v1/gov_audience_flagging/flags/{f['id']}/waive", json={"reason": "approved by DPO"})
        assert w["status"] == "waived"
        trino(f"SELECT email FROM {t}", user="accept_s7_svc_bi", source="accept-s7-dashboard")
        import time
        time.sleep(75)  # one worker cycle (60s)
        fl2 = flags()
        assert len(fl2) == 1 and fl2[0]["status"] == "waived" and fl2[0]["waiver_reason"] == "approved by DPO", fl2
        assert len(api.json_ok("GET", "/api/v1/incidents", params={"kind": "sensitive_exposure", "fqn": t})["items"]) == 1
    finally:
        for i in ids:
            api.delete(f"/api/v1/impact_analysis/consumers/{i}")


def test_unregistered_service_account_reading_pii_is_flagged(api, trino, wait_until, evidence, rules):
    ev = evidence("S7.3")
    t = _new_table(trino, api, "unreg", "id bigint, email varchar", "VALUES (1,'a')")
    _tag(api, f"{t}.email", "pii")
    ev.step("an account that is not a registered consumer and not a team member reads the pii column")
    trino(f"SELECT email FROM {t}", user="accept_s7_svc_unknown", source="accept-s7-unknown-app")
    fl = wait_until(lambda: [f for f in api.json_ok("GET", "/api/v1/gov_audience_flagging/flags")["items"] if f["fqn"] == t],
                    timeout=150, interval=5, desc="unregistered consumer flag")
    ev.data("flags", fl)
    assert fl[0]["consumer_label"] == "accept_s7_svc_unknown" and fl[0]["reason"] == "unregistered consumer"
