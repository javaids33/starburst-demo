import io
import json
import zipfile

from starkey_api.features.bundle_export import format as fmt
from starkey_api.testing.db import app_client

from .conftest import CANARY, strip_volatile

BODY = {"catalogs": [], "schemas": ["iceberg.demo"], "providers": []}


async def _client(ctx, user="admin"):
    return app_client(["bundle_export"], ctx=ctx, user=user)


async def test_admin_only(ctx):
    async with app_client(["bundle_export"], ctx=ctx, user="alice") as c:
        assert (await c.post("/api/v1/bundle_export/exports", json=BODY)).status_code == 403
        assert (await c.get("/api/v1/bundle_export/exports")).status_code == 403
        assert (await c.get("/api/v1/bundle_export/providers")).status_code == 403


async def test_export_download_verify_and_tamper(ctx, db):
    async with app_client(["bundle_export"], ctx=ctx, user="admin") as c:
        r = await c.post("/api/v1/bundle_export/exports", json=BODY)
        assert r.status_code == 200, r.text
        body = r.json()
        paths = [f["path"] for f in body["files"]]
        assert paths == sorted(paths)
        assert "business_logic/rules.json" in paths  # dummy provider included
        assert body["required_secrets"] == ["svc.token"]
        assert body["signed"] is True
        dl = await c.get(f"/api/v1/bundle_export/exports/{body['id']}/download")
        assert dl.status_code == 200 and dl.headers["content-type"] == "application/zip"
        assert fmt.verify(dl.content, "unit-test-key") == []
        manifest, files = fmt.read(dl.content)
        for f in manifest["files"]:
            assert fmt.sha256_hex(files[f["path"]]) == f["sha256"]
        assert not any(p.startswith("ddl/iceberg/demo/mv") for p in files)  # managed MV tables absent
        # tamper
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(dl.content)) as zi, zipfile.ZipFile(out, "w") as zo:
            for i in zi.infolist():
                data = zi.read(i)
                zo.writestr(i.filename, data + b"-- x\n" if i.filename.startswith("ddl/") else data)
        assert fmt.verify(out.getvalue(), "unit-test-key")
        assert (await c.get(f"/api/v1/bundle_export/exports/{body['id']}/verify")).json() == {"ok": True, "errors": []}
        lst = (await c.get("/api/v1/bundle_export/exports")).json()
        assert lst["total"] == 1 and lst["items"][0]["actor"] == "admin" and "blob" not in lst["items"][0]
        base = f"/api/v1/bundle_export/exports/{body['id']}/file"
        pv = (await c.get(base, params={"path": "schemas/iceberg/demo.sql"})).json()
        assert "CREATE SCHEMA" in pv["content"]
        assert (await c.get(base, params={"path": "nope"})).status_code == 404
        assert (await c.get("/api/v1/bundle_export/exports/not-a-uuid/download")).status_code == 404


async def test_two_exports_identical_except_created_at(ctx):
    async with app_client(["bundle_export"], ctx=ctx, user="admin") as c:
        ids = [(await c.post("/api/v1/bundle_export/exports", json=BODY)).json()["id"] for _ in range(2)]
        blobs = [(await c.get(f"/api/v1/bundle_export/exports/{i}/download")).content for i in ids]
    (m1, f1), (m2, f2) = (fmt.read(b) for b in blobs)
    assert f1 == f2 and strip_volatile(m1) == strip_volatile(m2)
    # only the manifest entry may differ at the zip level
    z1, z2 = (zipfile.ZipFile(io.BytesIO(b)) for b in blobs)
    for n in z1.namelist():
        if n != "manifest.json":
            assert z1.read(n) == z2.read(n)
    assert [i.date_time for i in z1.infolist()] == [i.date_time for i in z2.infolist()]


async def test_unsigned_without_key(ctx, monkeypatch):
    monkeypatch.delenv("STARKEY_BUNDLE_KEY")
    async with app_client(["bundle_export"], ctx=ctx, user="admin") as c:
        body = (await c.post("/api/v1/bundle_export/exports", json=BODY)).json()
        assert body["signed"] is False
        assert (await c.get("/api/v1/bundle_export/providers")).json()["signing"] is False


async def test_secret_canary_absent_and_guard(ctx, trino):
    ctx.settings.secret_key = CANARY
    async with app_client(["bundle_export"], ctx=ctx, user="admin") as c:
        body = (await c.post("/api/v1/bundle_export/exports", json=BODY)).json()
        blob = (await c.get(f"/api/v1/bundle_export/exports/{body['id']}/download")).content
        _, files = fmt.read(blob)
        assert all(CANARY.encode() not in v and b"unit-test-key" not in v for v in files.values())
        # a provider leaking the platform secret is refused
        trino.when(r"^SHOW CREATE VIEW .*\"v\"", rows=[[f"CREATE VIEW iceberg.demo.v AS SELECT '{CANARY}'"]])
        r = await c.post("/api/v1/bundle_export/exports", json=BODY)
        assert r.status_code == 422 and "secret" in r.json()["detail"]


async def test_validation(ctx):
    async with app_client(["bundle_export"], ctx=ctx, user="admin") as c:
        assert (await c.post("/api/v1/bundle_export/exports", json={"providers": ["nope"]})).status_code == 422
        assert (await c.post("/api/v1/bundle_export/exports", json={"schemas": ["bad"]})).status_code == 422
        assert (await c.post("/api/v1/bundle_export/exports", json={"catalogs": ["x;drop"]})).status_code == 422
        assert (await c.post("/api/v1/bundle_export/exports", json={"zzz": 1})).status_code == 422
        pr = (await c.get("/api/v1/bundle_export/providers/")).json()
        assert [p["id"] for p in pr["items"]] == ["schemas", "ddl", "comments", "business_logic"]
        cat = (await c.get("/api/v1/bundle_export/catalogs")).json()
        assert [x["name"] for x in cat["items"]] == ["iceberg"]
        sc = (await c.get("/api/v1/bundle_export/catalogs/iceberg/schemas")).json()
        assert [x["name"] for x in sc["items"]] == ["demo"]


async def test_provider_subset_and_service_verify(ctx):
    async with app_client(["bundle_export"], ctx=ctx, user="admin") as c:
        body = (await c.post("/api/v1/bundle_export/exports", json={**BODY, "providers": ["schemas"]})).json()
        assert [f["path"] for f in body["files"]] == ["schemas/iceberg/demo.sql"]
        svc = ctx.registry.service("bundle_export")
        blob = (await c.get(f"/api/v1/bundle_export/exports/{body['id']}/download")).content
        assert svc.verify(blob, "unit-test-key") == []
        man = json.loads(zipfile.ZipFile(io.BytesIO(blob)).read("manifest.json"))
        assert man["providers"] == [{"id": "schemas", "order": 20}]
