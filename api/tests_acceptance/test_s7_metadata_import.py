"""S7.1 (bulk path): contacts and tags can be loaded in bulk from CSV/YAML (gov_metadata_import) and round-trip."""

from __future__ import annotations

import uuid

CONTACT_FIELDS = ("owner", "team", "oncall", "support_channel")


def _clear(api, fqn: str) -> None:
    for t in api.json_ok("GET", f"/api/v1/gov_tags/objects/{fqn}/tags")["items"]:
        api.delete(f"/api/v1/gov_tags/objects/{fqn}/tags", params={"key": t["key"]})
    api.put(f"/api/v1/gov_tags/objects/{fqn}/contacts", json={f: None for f in CONTACT_FIELDS})


def _post(api, content: str, name: str, **params):
    return api.json_ok("POST", "/api/v1/gov_metadata_import/import", params=params,
                       files={"file": (name, content.encode(), "text/plain")})


def test_bulk_import_dry_run_manual_wins_and_round_trip(api, evidence):
    ev = evidence("S7.1")
    run = uuid.uuid4().hex[:6]
    a, b, manual = (f"iceberg.accept_s7_imp.t_{run}_{x}" for x in "abm")
    for f in (a, b, manual):
        _clear(api, f)
    api.json_ok("PUT", f"/api/v1/gov_tags/objects/{manual}/contacts", json={"owner": "manual.owner"})

    csv = ("fqn,owner,team,oncall,support_channel,tag.domain,tag.tier\n"
           f"{a},imp.alice,data-eng,pager-a,#imp-a,sales,gold\n"
           f"{b},imp.bob,finance,,#imp-b,ops,\n"
           f"{manual},imp.override,data-eng,,,,\n"
           "not a valid fqn !!,x,,,,,\n")
    ev.step("dry run reports but writes nothing")
    dry = _post(api, csv, "meta.csv", dry_run=True)
    ev.data("dry_run", dry)
    assert api.json_ok("GET", f"/api/v1/gov_tags/objects/{a}/contacts") in ({}, {"owner": None}) or \
        not api.json_ok("GET", f"/api/v1/gov_tags/objects/{a}/tags")["items"]
    assert not api.json_ok("GET", f"/api/v1/gov_tags/objects/{a}/tags")["items"]

    ev.step("real import: rows applied, manual owner skipped, malformed row reported without aborting")
    rep = _post(api, csv, "meta.csv")
    ev.data("report", rep)
    assert rep["errors"], rep
    eff_a = api.json_ok("GET", f"/api/v1/gov_tags/objects/{a}/effective")
    assert eff_a["contacts"]["owner"]["value"] == "imp.alice" and eff_a["contacts"]["support_channel"]["value"] == "#imp-a"
    tags = {t["key"]: t["value"] for t in api.json_ok("GET", f"/api/v1/gov_tags/objects/{a}/tags")["items"]}
    assert tags.get("domain") == "sales" and tags.get("tier") == "gold", tags
    assert api.json_ok("GET", f"/api/v1/gov_tags/objects/{b}/effective")["contacts"]["team"]["value"] == "finance"
    assert api.json_ok("GET", f"/api/v1/gov_tags/objects/{manual}/effective")["contacts"]["owner"]["value"] == "manual.owner"

    ev.step("export contains the imported objects, re-import is a no-op")
    exp = api.get("/api/v1/gov_metadata_import/export", params={"format": "csv"})
    assert exp.status_code == 200 and a in exp.text and b in exp.text
    again = _post(api, exp.text, "export.csv")
    ev.data("reimport", again)
    assert not again["errors"], again
    assert api.json_ok("GET", f"/api/v1/gov_tags/objects/{a}/effective")["contacts"]["owner"]["value"] == "imp.alice"
    for f in (a, b, manual):
        _clear(api, f)
