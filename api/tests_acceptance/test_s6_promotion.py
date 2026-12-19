"""S6.3 Environment promotion and S6.4 Portable business logic.

A source environment (this stack) holds a catalog, schema, tables, comments, a job, a quality check, a business-logic
view, a team with a schema grant (permissions). It is exported as one signed-or-unsigned .tcbundle; the objects are then
destroyed (standing in for a fresh target environment) and the bundle is imported through the plan/apply flow, both as a
downloaded file (air-gapped path) and pushed through the environment registry. No second Trino is needed because the
bundle carries definitions, not data; the target's state is checked through the API and Trino.
"""

from __future__ import annotations

import io
import zipfile

SCHEMA = "accept_s6_promo"
TEAM = "accept_s6_team"
CATALOG = "accept_s6_prom_pg"
JOB = "accept_s6_job"
CHECK = "accept_s6_rowcount"
VIEW = f"iceberg.{SCHEMA}.accept_s6_v_big"
TABLE = f"iceberg.{SCHEMA}.accept_s6_orders"
PROVIDERS = ["catalogs", "teams", "workflow_rbac", "schemas", "ddl", "comments", "jobs", "quality_checks",
             "business_logic"]
PG_URL = "jdbc:postgresql://postgres:5432/console"
SECRET_REF = f"catalogs.{CATALOG}.connection-password"


def _mine(item: dict) -> bool:
    """Our objects; excludes the ddl/schema items that selecting the catalog also pulls in for its remote tables."""
    if item["provider"] != "catalogs" and (f"/{CATALOG}/" in item["item_id"] or item["name"].startswith(f"{CATALOG}.")):
        return False
    return "accept_s6" in item["item_id"] or "accept_s6" in item["name"]


def _items(api, path: str) -> list[dict]:
    r = api.json_ok("GET", path)
    return r.get("items", r)


def _cleanup(api, trino) -> None:
    trino(f"DROP VIEW IF EXISTS {VIEW}", check=False)
    trino(f"DROP TABLE IF EXISTS {TABLE}", check=False)
    trino(f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}", check=False)
    api.delete(f"/api/v1/catalogs_admin/catalogs/{CATALOG}", params={"confirm": CATALOG})
    for a in _items(api, "/api/v1/business_logic/assets"):
        if "accept_s6" in a["fqname"]:
            api.delete(f"/api/v1/business_logic/assets/{a['id']}")
    for c in _items(api, "/api/v1/quality_checks/checks"):
        if c["name"] == CHECK:
            api.delete(f"/api/v1/quality_checks/checks/{c['id']}")
    for j in _items(api, "/api/v1/jobs/jobs"):
        if j["name"] == JOB:
            api.delete(f"/api/v1/jobs/jobs/{j['id']}")
    api.delete(f"/api/v1/workflow_rbac/grants/{TEAM}/iceberg/{SCHEMA}")
    for t in _items(api, "/api/v1/teams"):
        if t["name"] == TEAM:
            api.delete(f"/api/v1/teams/{t['id']}")


def _seed(api, trino, ev) -> None:
    _cleanup(api, trino)
    trino(f"CREATE SCHEMA iceberg.{SCHEMA}")
    trino(f"CREATE TABLE {TABLE} (id bigint, note varchar)")
    trino(f"INSERT INTO {TABLE} VALUES (1, 'a'), (2, 'b'), (3, 'c')")
    trino(f"COMMENT ON TABLE {TABLE} IS 'promoted orders (accept_s6)'")
    trino(f"COMMENT ON COLUMN {TABLE}.note IS 'free text note'")
    api.json_ok("POST", "/api/v1/catalogs_admin/catalogs", json={
        "name": CATALOG, "connector": "postgresql",
        "properties": {"connection-url": PG_URL, "connection-user": "console", "connection-password": "console"}})
    api.json_ok("POST", "/api/v1/teams", json={"name": TEAM, "cost_center": "cc-s6", "oncall": "s6@example.test"})
    api.json_ok("POST", "/api/v1/teams/members", json={"team": TEAM, "user_name": "accept_s6_member", "role": "editor"})
    api.json_ok("POST", "/api/v1/workflow_rbac/grants",
                json={"team": TEAM, "catalog": "iceberg", "schema_name": SCHEMA, "allow_write": True})
    api.json_ok("POST", "/api/v1/jobs/jobs", json={
        "name": JOB, "team": TEAM, "statements": [{"kind": "sql", "sql": f"SELECT count(*) FROM {TABLE}"}]})
    api.json_ok("POST", "/api/v1/quality_checks/checks", json={
        "fqn": TABLE, "name": CHECK, "kind": "row_count_min", "params": {"min": 1}, "severity": "warning"})
    asset = api.json_ok("POST", "/api/v1/business_logic/assets", json={
        "kind": "view", "fqname": VIEW, "sql": f"SELECT id, note FROM {TABLE} WHERE id >= 2",
        "description": "orders with id >= 2 (accept_s6)"})
    api.json_ok("POST", f"/api/v1/business_logic/assets/{asset['id']}/deploy")
    ev.step(f"seeded source env: schema, table(3 rows), comments, catalog {CATALOG}, team+member+grant, job, check, view")


def _export(api) -> dict:
    return api.json_ok("POST", "/api/v1/bundle_export/exports", json={
        "catalogs": [CATALOG], "providers": PROVIDERS, "schemas": [f"iceberg.{SCHEMA}"]})


def _destroy_and_check_gone(api, trino, ev) -> None:
    _cleanup(api, trino)
    schemas = {r[0] for r in trino("SHOW SCHEMAS FROM iceberg")["rows"]}
    assert SCHEMA not in schemas
    assert api.get(f"/api/v1/catalogs_admin/catalogs/{CATALOG}").status_code == 404
    assert not [t for t in _items(api, "/api/v1/teams") if t["name"] == TEAM]
    ev.step("source objects destroyed: target is 'empty'")


def _assert_promoted(api, trino, ev) -> None:
    # structure + comments (data is not part of a bundle)
    assert [r[0] for r in trino(f"SELECT column_name FROM iceberg.information_schema.columns "
                                f"WHERE table_schema = '{SCHEMA}' AND table_name = 'accept_s6_orders' "
                                "ORDER BY ordinal_position")["rows"]] == ["id", "note"]
    cm = trino("SELECT comment FROM system.metadata.table_comments WHERE catalog_name='iceberg' "
               f"AND schema_name='{SCHEMA}' AND table_name='accept_s6_orders'")["rows"]
    assert cm and "promoted orders" in cm[0][0]
    # catalog is live with its secret re-supplied on the target
    assert any(r[0] == CATALOG for r in trino("SHOW CATALOGS")["rows"])
    assert int(trino(f"SELECT count(*) FROM {CATALOG}.console_public.console_freshness")["rows"][0][0]) >= 0
    # permissions: team, member and schema grant
    assert [t for t in _items(api, "/api/v1/teams") if t["name"] == TEAM]
    members = _items(api, "/api/v1/teams/members")
    assert any(m["team"] == TEAM and m["user_name"] == "accept_s6_member" and m["role"] == "editor" for m in members)
    grants = _items(api, f"/api/v1/workflow_rbac/grants?team={TEAM}")
    assert any(g["catalog"] == "iceberg" and g["schema_name"] == SCHEMA and g["allow_write"] for g in grants)
    # job, quality check, business logic
    assert [j for j in _items(api, "/api/v1/jobs/jobs") if j["name"] == JOB]
    assert [c for c in _items(api, "/api/v1/quality_checks/checks") if c["name"] == CHECK]
    asset = api.json_ok("GET", f"/api/v1/business_logic/assets/{VIEW}")
    assert asset["deployed"] is True
    ev.step("target now has schema/table/comments/catalog/team/grant/job/check/business-logic view")


def _plan_and_apply(api, trino, ev, plan: dict) -> dict:
    """Plan (read-only) -> supply secrets -> apply catalogs -> replan -> apply everything else."""
    pid = plan["id"]
    ev.step(f"plan {pid}: {plan['counts']}")
    assert SCHEMA not in {r[0] for r in trino("SHOW SCHEMAS FROM iceberg")["rows"]}  # planning ran no DDL
    cat = next(i for i in plan["items"] if i["provider"] == "catalogs" and CATALOG in i["name"])
    # secrets never travel in the bundle: the catalog is blocked until its password is supplied on the target
    assert cat["action"] == "blocked" and SECRET_REF in cat["missing_secrets"], cat
    stored = api.json_ok("POST", f"/api/v1/bundle_import/plans/{pid}/secrets", json={SECRET_REF: "console"})
    assert stored["missing"] == []
    plan = api.json_ok("POST", f"/api/v1/bundle_import/plans/{pid}/replan")
    cat = next(i for i in plan["items"] if i["provider"] == "catalogs" and CATALOG in i["name"])
    assert cat["action"] in ("create", "update"), cat
    first = api.json_ok("POST", f"/api/v1/bundle_import/plans/{pid}/apply",
                        json={"item_ids": [cat["item_id"]], "on_conflict": "skip"})
    assert first["counts"] == {"ok": 1}, first
    # the target's remote schemas now resolve, so the rest of the bundle can be planned for real
    plan = api.json_ok("POST", f"/api/v1/bundle_import/plans/{pid}/replan")
    mine = [i for i in plan["items"] if _mine(i)]
    provs = {i["provider"] for i in mine}
    ev.step(f"replan: {len(mine)} accept_s6 items across {sorted(provs)}")
    assert {"catalogs", "teams", "workflow_rbac", "schemas", "ddl", "comments", "jobs", "quality_checks",
            "business_logic"} <= provs, provs
    # comments can only be planned once their table exists, so they follow in a second apply pass
    waiting = [i for i in mine if i["action"] == "blocked"]
    assert all(i["provider"] == "comments" for i in waiting), [(i["item_id"], i["action"], i["warnings"]) for i in waiting]
    assert all(i["action"] in ("create", "update", "noop", "blocked") for i in mine)
    todo = [i["item_id"] for i in mine if i["action"] in ("create", "update") and i["provider"] != "catalogs"]
    applied = api.json_ok("POST", f"/api/v1/bundle_import/plans/{pid}/apply",
                          json={"item_ids": todo, "on_conflict": "skip"})
    ev.step(f"apply pass 1: {applied['counts']}")
    assert applied["status"] == "applied" and not [r for r in applied["results"] if r["status"] == "failed"], applied
    plan = api.json_ok("POST", f"/api/v1/bundle_import/plans/{pid}/replan")
    cm = [i for i in plan["items"] if _mine(i) and i["provider"] == "comments"]
    assert cm and all(i["action"] in ("update", "noop") for i in cm), [(i["item_id"], i["action"]) for i in cm]
    applied = api.json_ok("POST", f"/api/v1/bundle_import/plans/{pid}/apply",
                          json={"item_ids": [i["item_id"] for i in cm if i["action"] == "update"],
                                "on_conflict": "skip"})
    ev.step(f"apply pass 2 (comments): {applied['counts']}")
    assert not [r for r in applied["results"] if r["status"] == "failed"], applied
    assert _items(api, f"/api/v1/bundle_import/plans/{pid}/results")
    return applied


def test_promote_bundle_air_gapped_file_roundtrip(api, trino, evidence):
    ev = evidence("S6.3", "S6.4")
    _seed(api, trino, ev)
    try:
        exp = _export(api)
        ev.data("export", exp)
        files = {f["path"] for f in exp["files"]}
        prov_in_bundle = {p.split("/", 1)[0] for p in files}
        ev.step(f"export {exp['id']}: {len(files)} files from providers {sorted(prov_in_bundle)}; "
                f"required secrets {exp['required_secrets']}")
        assert set(PROVIDERS) <= prov_in_bundle
        assert SECRET_REF in exp["required_secrets"]
        assert api.json_ok("GET", f"/api/v1/bundle_export/exports/{exp['id']}/verify")["ok"] is True

        # the bundle never contains secret values
        dl = api.get(f"/api/v1/bundle_export/exports/{exp['id']}/download")
        assert dl.status_code == 200 and dl.headers["content-type"].startswith("application/zip")
        blob = dl.content
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            cat_doc = zf.read(f"catalogs/{CATALOG}.json").decode()
            assert "$secret_ref" in cat_doc and "connection-password\": \"" not in cat_doc
            ev.step("catalog file carries a $secret_ref, not the password")
        cl = api.json_ok("GET", f"/api/v1/bundle_tools/checklist/{exp['id']}")
        assert any(s["ref"] == SECRET_REF for s in cl["secrets"])
        assert {i["provider"] for i in cl["items"]} >= set(PROVIDERS)

        _destroy_and_check_gone(api, trino, ev)
        # import on the "target": upload the downloaded file (works with no network path between envs)
        plan = api.json_ok("POST", "/api/v1/bundle_import/plans",
                           files={"file": ("promo.tcbundle", blob, "application/zip")})
        _plan_and_apply(api, trino, ev, plan)
        _assert_promoted(api, trino, ev)

        # idempotent: planning the same bundle again finds nothing left to do for our objects
        plan2 = api.json_ok("POST", "/api/v1/bundle_import/plans",
                            files={"file": ("promo.tcbundle", blob, "application/zip")})
        left = [(i["item_id"], i["action"]) for i in plan2["items"]
                if _mine(i) and i["action"] not in ("noop",) and i["provider"] != "catalogs"]
        ev.step(f"re-plan: non-noop accept_s6 items: {left}")
        assert not left, left
        # business-logic view serves the same rows as in the source (data is re-created separately)
        trino(f"INSERT INTO {TABLE} VALUES (1, 'a'), (2, 'b'), (3, 'c')")
        assert sorted(r[0] for r in trino(f"SELECT id FROM {VIEW}")["rows"]) == [2, 3]
    finally:
        _cleanup(api, trino)


def test_tampered_bundle_is_rejected(api, trino, evidence):
    ev = evidence("S6.3", "S6.4")
    _seed(api, trino, ev)
    try:
        exp = _export(api)
        blob = api.get(f"/api/v1/bundle_export/exports/{exp['id']}/download").content
        src = zipfile.ZipFile(io.BytesIO(blob))
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zf:
            for n in src.namelist():
                data = src.read(n)
                if n.startswith("ddl/") and n.endswith("orders.sql"):
                    data = data + b"-- tampered\nDROP SCHEMA iceberg.default;\n"
                zf.writestr(n, data)
        r = api.post("/api/v1/bundle_import/plans", files={"file": ("t.tcbundle", out.getvalue(), "application/zip")})
        ev.step(f"tampered upload -> {r.status_code}: {r.text[:200]}")
        assert r.status_code == 400 and "sha256 mismatch" in r.text
        r = api.post("/api/v1/bundle_import/plans", files={"file": ("x.tcbundle", b"not a zip", "application/zip")})
        assert r.status_code == 400
    finally:
        _cleanup(api, trino)


def test_push_to_registered_environment_and_air_gap_guard(api, trino, evidence):
    """Environment registry + built-in promotion: push an export to a registered env's API, then apply there.

    The registered 'uat' env points at this stack's own API (the only API running); that exercises the real push
    transport (multipart POST to <api_url>/api/v1/bundle_import/plans with a bearer-less admin header)."""
    ev = evidence("S6.3")
    env, locked = "accept_s6_uat", "accept_s6_vault"
    for n in (env, locked):
        api.delete(f"/api/v1/environments/envs/{n}")
    _seed(api, trino, ev)
    try:
        api.json_ok("POST", "/api/v1/environments/envs", json={
            "name": env, "kind": "uat", "trino_url": "http://trino:8080", "api_url": "http://localhost:8700"})
        api.json_ok("POST", "/api/v1/environments/envs", json={
            "name": locked, "kind": "prod", "trino_url": "http://vault:8080", "air_gapped": True})
        envs = {e["name"]: e for e in _items(api, "/api/v1/environments/envs")}
        assert envs[env]["kind"] == "uat" and envs[locked]["air_gapped"] is True
        assert any(e["is_local"] for e in envs.values())
        ping = api.json_ok("POST", f"/api/v1/environments/envs/{env}/ping")
        ev.step(f"ping {env}: {ping}")
        assert ping["ok"] is True

        exp = _export(api)
        # air-gapped targets refuse push: the bundle must be carried over as a file
        r = api.post("/api/v1/bundle_import/push", json={"export_id": exp["id"], "env": locked})
        ev.step(f"push to air-gapped env -> {r.status_code}: {r.text[:160]}")
        assert r.status_code == 409 and "air-gapped" in r.text
        # pushing to the local env is refused too
        local = next(n for n, e in envs.items() if e["is_local"])
        assert api.post("/api/v1/bundle_import/push", json={"export_id": exp["id"], "env": local}).status_code == 422

        _destroy_and_check_gone(api, trino, ev)
        pushed = api.json_ok("POST", "/api/v1/bundle_import/push", json={"export_id": exp["id"], "env": env})
        ev.step(f"pushed to {env}: remote plan {pushed['remote_plan_id']}")
        plan = api.json_ok("GET", f"/api/v1/bundle_import/plans/{pushed['remote_plan_id']}")
        assert plan["source_env"] == exp["source_env"]
        _plan_and_apply(api, trino, ev, plan)
        _assert_promoted(api, trino, ev)
    finally:
        _cleanup(api, trino)
        for n in (env, locked):
            api.delete(f"/api/v1/environments/envs/{n}")


def test_bundle_diff_shows_drift_between_environments(api, trino, evidence):
    ev = evidence("S6.3")
    _seed(api, trino, ev)
    try:
        exp = _export(api)
        trino(f"COMMENT ON TABLE {TABLE} IS 'changed after export (accept_s6)'")
        d = api.json_ok("POST", "/api/v1/bundle_tools/diff", json={
            "left": {"export_id": exp["id"]},
            "right": {"live": {"providers": ["comments"], "schemas": [f"iceberg.{SCHEMA}"]}}})
        ev.data("diff", d)
        text = str(d)
        ev.step(f"diff keys: {list(d)[:8]}")
        assert "changed after export" in text and "promoted orders" in text
    finally:
        _cleanup(api, trino)


def test_business_logic_is_versioned_validated_and_portable(api, trino, evidence):
    """S6.4: logic lives in the platform as versioned assets; export/import reproduces it elsewhere intact."""
    ev = evidence("S6.4")
    _seed(api, trino, ev)
    try:
        v2 = api.json_ok("PUT", f"/api/v1/business_logic/assets/{VIEW}", json={
            "sql": f"SELECT id, note FROM {TABLE} WHERE id >= 3", "note": "tighten filter"})
        assert v2["current_version"] == 2 and v2["stale"] is True  # deployed v1, current v2
        versions = api.json_ok("GET", f"/api/v1/business_logic/assets/{VIEW}/versions")["items"]
        assert [v["version"] for v in versions] == [2, 1]
        val = api.json_ok("POST", f"/api/v1/business_logic/assets/{VIEW}/validate")
        assert val["ok"] is True
        deps = api.json_ok("GET", f"/api/v1/business_logic/assets/{VIEW}/dependencies")
        assert TABLE in deps["reads"]
        # invalid logic cannot be deployed
        api.json_ok("PUT", f"/api/v1/business_logic/assets/{VIEW}", json={
            "sql": f"SELECT nope FROM {TABLE}", "note": "broken on purpose"})
        bad = api.post(f"/api/v1/business_logic/assets/{VIEW}/deploy")
        ev.step(f"deploy of invalid logic -> {bad.status_code}")
        assert bad.status_code == 422
        api.json_ok("PUT", f"/api/v1/business_logic/assets/{VIEW}", json={
            "sql": f"SELECT id, note FROM {TABLE} WHERE id >= 3", "note": "fixed"})
        dep = api.json_ok("POST", f"/api/v1/business_logic/assets/{VIEW}/deploy")
        assert dep["deployed"] and not dep["stale"]
        assert [r[0] for r in trino(f"SELECT id FROM {VIEW}")["rows"]] == [3]

        # a memory-catalog routine is portable too
        fn = "memory.default.accept_s6_double"
        api.delete(f"/api/v1/business_logic/assets/{fn}")
        r = api.json_ok("POST", "/api/v1/business_logic/assets", json={
            "kind": "routine", "fqname": fn,
            "sql": "CREATE FUNCTION memory.default.accept_s6_double(x bigint) RETURNS bigint RETURN x * 2"})
        api.json_ok("POST", f"/api/v1/business_logic/assets/{r['id']}/deploy")
        assert trino(f"SELECT {fn}(21)")["rows"][0][0] == 42

        exp = api.json_ok("POST", "/api/v1/bundle_export/exports", json={
            "providers": ["business_logic"]})
        paths = {f["path"] for f in exp["files"]}
        assert {f"business_logic/assets/{VIEW}.sql", f"business_logic/assets/{fn}.sql"} <= paths
        blob = api.get(f"/api/v1/bundle_export/exports/{exp['id']}/download").content
        want_sql = api.json_ok("GET", f"/api/v1/business_logic/assets/{VIEW}")["sql"]

        # lose the logic in the target, then import the bundle
        trino(f"DROP VIEW {VIEW}")
        trino(f"DROP FUNCTION IF EXISTS {fn}(bigint)", check=False)
        for ref in (VIEW, fn):
            assert api.delete(f"/api/v1/business_logic/assets/{ref}").status_code == 204
        plan = api.json_ok("POST", "/api/v1/bundle_import/plans", files={"file": ("bl.tcbundle", blob)})
        acts = {i["name"]: i["action"] for i in plan["items"]}
        ev.step(f"plan actions: {acts}")
        assert acts[VIEW] == "create" and acts[fn] == "create"
        mine = [i["item_id"] for i in plan["items"] if _mine(i)]
        applied = api.json_ok("POST", f"/api/v1/bundle_import/plans/{plan['id']}/apply", json={"item_ids": mine})
        assert applied["status"] == "applied", applied
        back = api.json_ok("GET", f"/api/v1/business_logic/assets/{VIEW}")
        assert back["sql"] == want_sql and back["deployed"] is True
        assert [r[0] for r in trino(f"SELECT id FROM {VIEW}")["rows"]] == [3]
        assert trino(f"SELECT {fn}(5)")["rows"][0][0] == 10
        # re-import is a no-op (safe to repeat)
        plan2 = api.json_ok("POST", "/api/v1/bundle_import/plans", files={"file": ("bl.tcbundle", blob)})
        assert {i["action"] for i in plan2["items"] if _mine(i)} == {"noop"}, plan2["counts"]
    finally:
        api.delete("/api/v1/business_logic/assets/memory.default.accept_s6_double")
        trino("DROP FUNCTION IF EXISTS memory.default.accept_s6_double(bigint)", check=False)
        _cleanup(api, trino)


def test_views_are_created_after_the_tables_they_read(api, trino, evidence):
    """Bundle apply must respect object dependencies: a view whose name sorts before its base table still imports."""
    ev = evidence("S6.3")
    schema = "accept_s6_order"
    tbl, view = f"iceberg.{schema}.accept_s6_zbase", f"iceberg.{schema}.accept_s6_aview"

    def cleanup():
        trino(f"DROP VIEW IF EXISTS {view}", check=False)
        trino(f"DROP TABLE IF EXISTS {tbl}", check=False)
        trino(f"DROP SCHEMA IF EXISTS iceberg.{schema}", check=False)

    cleanup()
    try:
        trino(f"CREATE SCHEMA iceberg.{schema}")
        trino(f"CREATE TABLE {tbl} (id bigint)")
        trino(f"CREATE VIEW {view} AS SELECT id FROM {tbl}")
        exp = api.json_ok("POST", "/api/v1/bundle_export/exports",
                          json={"providers": ["schemas", "ddl"], "schemas": [f"iceberg.{schema}"]})
        blob = api.get(f"/api/v1/bundle_export/exports/{exp['id']}/download").content
        cleanup()
        plan = api.json_ok("POST", "/api/v1/bundle_import/plans", files={"file": ("o.tcbundle", blob)})
        applied = api.json_ok("POST", f"/api/v1/bundle_import/plans/{plan['id']}/apply", json={})
        ev.step(f"apply: {applied['counts']}; failures: "
                f"{[(r['item_id'], r['error']) for r in applied['results'] if r['status'] == 'failed']}")
        assert applied["status"] == "applied", applied["results"]
        assert trino(f"SELECT count(*) FROM {view}")["rows"][0][0] == 0
    finally:
        cleanup()
