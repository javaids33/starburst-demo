# ruff: noqa: E501
import io
import re
import zipfile

import httpx

from console_api.features.bundle_import import service
from console_api.testing.db import app_client, make_ctx

from .conftest import NOTIFY_FILES, SECRET_VALUE, MemDb, make_bundle

BASE = "/api/v1/bundle_import"


def _files(data: bytes):
    return {"file": ("b.tcbundle", data, "application/zip")}


def _tamper(data: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zi, zipfile.ZipFile(out, "w") as zo:
        for i in zi.infolist():
            d = zi.read(i)
            zo.writestr(i.filename, d + b"-- x\n" if i.filename.startswith("ddl/") else d)
    return out.getvalue()


def actions(plan):
    return {i["item_id"]: i["action"] for i in plan["items"]}


async def test_admin_only(ctx):
    async with app_client(["bundle_export", "bundle_import"], ctx=ctx, user="alice") as c:
        assert (await c.post(f"{BASE}/plans", files=_files(make_bundle()))).status_code == 403
        assert (await c.get(f"{BASE}/plans")).status_code == 403
        assert (await c.post(f"{BASE}/push", json={"export_id": "x", "env": "e"})).status_code == 403


async def test_tampered_400_no_plan(ctx, db, trino):
    async with app_client(["bundle_export", "bundle_import"], ctx=ctx, user="admin") as c:
        r = await c.post(f"{BASE}/plans", files=_files(_tamper(make_bundle())))
        assert r.status_code == 400
        assert any("sha256 mismatch" in e for e in r.json()["detail"]["errors"])
        assert db.plans == {} and trino.calls == []
        # bundle signed with another key
        r = await c.post(f"{BASE}/plans", files=_files(make_bundle(key="other-key")))
        assert r.status_code == 400 and "signature mismatch" in r.json()["detail"]["errors"]
        # unsigned bundle while a key is configured
        assert (await c.post(f"{BASE}/plans", files=_files(make_bundle(key=None)))).status_code == 400
        assert (await c.post(f"{BASE}/plans", files=_files(b"not a zip"))).status_code == 400
        assert db.plans == {}


async def test_signed_bundle_without_key_is_accepted_with_warning(ctx, monkeypatch):
    monkeypatch.delenv("CONSOLE_BUNDLE_KEY")
    async with app_client(["bundle_export", "bundle_import"], ctx=ctx, user="admin") as c:
        r = await c.post(f"{BASE}/plans", files=_files(make_bundle()))
        assert r.status_code == 200 and r.json()["warnings"]
        assert (await c.post(f"{BASE}/plans", files=_files(_tamper(make_bundle())))).status_code == 400


async def test_dry_run_zero_ddl_and_full_cycle(ctx, db, trino, apply_log):
    async with app_client(["bundle_export", "bundle_import"], ctx=ctx, user="admin") as c:
        r = await c.post(f"{BASE}/plans", files=_files(make_bundle()))
        assert r.status_code == 200, r.text
        plan = r.json()
        assert trino.ddl_statements() == []  # dry run executes zero DDL
        assert trino.calls  # but it did look at the live state
        assert actions(plan) == {
            "schemas/iceberg/demo.sql": "create",
            "ddl/iceberg/demo/t.sql": "create",
            "ddl/iceberg/demo/v.sql": "create",
            "comments/iceberg/demo/t.sql": "blocked",
        }
        assert (await c.get(f"{BASE}/plans/{plan['id']}")).json()["counts"] == plan["counts"]
        assert (await c.get(f"{BASE}/plans")).json()["total"] == 1

        r = await c.post(f"{BASE}/plans/{plan['id']}/apply", json={"item_ids": [], "on_conflict": "skip"})
        assert r.status_code == 200, r.text
        st = {x["item_id"]: x["status"] for x in r.json()["results"]}
        assert st["schemas/iceberg/demo.sql"] == "ok" and st["ddl/iceberg/demo/t.sql"] == "ok"
        # comments item was blocked at plan time (object absent): apply skips it, second pass handles it
        assert st["comments/iceberg/demo/t.sql"] == "skipped"
        ordered = [re.split(r"[(\n]| SECURITY| IF", x)[0].strip() for x in trino.ddl_statements()]
        assert ordered == ["CREATE SCHEMA", "CREATE TABLE iceberg.demo.t", "CREATE VIEW iceberg.demo.v"]

        plan2 = (await c.post(f"{BASE}/plans/{plan['id']}/replan")).json()
        assert actions(plan2)["comments/iceberg/demo/t.sql"] == "update"
        assert actions(plan2)["ddl/iceberg/demo/t.sql"] == "noop"  # location/case/whitespace normalised
        await c.post(f"{BASE}/plans/{plan['id']}/apply", json={"item_ids": ["comments/iceberg/demo/t.sql"]})
        # re-plan after apply: everything noop
        again = (await c.post(f"{BASE}/plans", files=_files(make_bundle()))).json()
        assert set(actions(again).values()) == {"noop"}, again["items"]
        n = len(trino.ddl_statements())
        r = await c.post(f"{BASE}/plans/{again['id']}/apply", json={"item_ids": [], "on_conflict": "skip"})
        assert {x["status"] for x in r.json()["results"]} == {"skipped"}
        assert len(trino.ddl_statements()) == n  # idempotent: nothing re-executed
        assert not any(s.upper().startswith("DROP") for s in trino.statements())
        res = (await c.get(f"{BASE}/plans/{plan['id']}/results")).json()
        assert res["total"] == 4 and all(x["status"] in ("ok", "skipped") for x in res["items"])


async def test_conflict_skip_and_fail(ctx, trino):
    trino.schemas.add(("iceberg", "demo"))
    trino.objects[("iceberg", "demo", "t")] = ("table", "create table iceberg.demo.t (other int)")
    async with app_client(["bundle_export", "bundle_import"], ctx=ctx, user="admin") as c:
        plan = (await c.post(f"{BASE}/plans", files=_files(make_bundle()))).json()
        a = actions(plan)
        assert a["ddl/iceberg/demo/t.sql"] == "conflict" and a["schemas/iceberg/demo.sql"] == "noop"
        assert a["ddl/iceberg/demo/v.sql"] == "create"
        r = await c.post(f"{BASE}/plans/{plan['id']}/apply", json={"on_conflict": "skip"})
        st = {x["item_id"]: x["status"] for x in r.json()["results"]}
        assert st["ddl/iceberg/demo/t.sql"] == "skipped" and st["ddl/iceberg/demo/v.sql"] == "ok"
        assert trino.objects[("iceberg", "demo", "t")][1] == "create table iceberg.demo.t (other int)"  # untouched
        r = await c.post(f"{BASE}/plans/{plan['id']}/apply", json={"on_conflict": "fail"})
        st = {x["item_id"]: x["status"] for x in r.json()["results"]}
        assert st["ddl/iceberg/demo/t.sql"] == "failed" and r.json()["status"] == "failed"
        assert st["ddl/iceberg/demo/v.sql"] == "skipped"  # not run after the failure


async def test_missing_provider_is_conflict(ctx):
    ctx.registry.unregister("bundle_provider", "notify")
    async with app_client(["bundle_export", "bundle_import"], ctx=ctx, user="admin") as c:
        plan = (await c.post(f"{BASE}/plans", files=_files(make_bundle(NOTIFY_FILES)))).json()
        it = next(i for i in plan["items"] if i["provider"] == "notify")
        assert it["action"] == "conflict" and it["summary"] == "provider not installed"
        assert actions(plan)["schemas/iceberg/demo.sql"] == "create"


async def test_secrets_block_only_their_item(ctx, trino, apply_log):
    async with app_client(["bundle_export", "bundle_import"], ctx=ctx, user="admin") as c:
        plan = (await c.post(f"{BASE}/plans", files=_files(make_bundle(NOTIFY_FILES)))).json()
        a = actions(plan)
        assert a["notify/slack.json"] == "blocked" and a["schemas/iceberg/demo.sql"] == "create"
        assert plan["secrets"] == [{"ref": "notify.slack_url", "present": False}]
        item = next(i for i in plan["items"] if i["provider"] == "notify")
        assert item["missing_secrets"] == ["notify.slack_url"]

        r = await c.post(f"{BASE}/plans/{plan['id']}/apply", json={})
        st = {x["item_id"]: x for x in r.json()["results"]}
        assert st["notify/slack.json"]["status"] == "skipped" and "missing secrets" in st["notify/slack.json"]["error"]
        assert st["schemas/iceberg/demo.sql"]["status"] == "ok"
        assert not any(x.startswith("notify") for x in apply_log)

        # unknown ref is rejected, value never echoed
        assert (await c.post(f"{BASE}/plans/{plan['id']}/secrets", json={"evil.ref": "x"})).status_code == 422
        r = await c.post(f"{BASE}/plans/{plan['id']}/secrets", json={"notify.slack_url": SECRET_VALUE})
        assert r.status_code == 200 and r.json() == {"stored": ["notify.slack_url"], "missing": []}
        assert SECRET_VALUE not in r.text
        assert ctx.registry.service("catalogs_admin").secrets == {"notify.slack_url": SECRET_VALUE}
        after = await c.get(f"{BASE}/plans/{plan['id']}")
        assert SECRET_VALUE not in after.text
        assert actions(after.json())["notify/slack.json"] == "create"
        r = await c.post(f"{BASE}/plans/{plan['id']}/apply", json={"item_ids": ["notify/slack.json"]})
        assert r.json()["results"][0]["status"] == "ok" and "notify:notify/slack.json" in apply_log
        assert SECRET_VALUE not in str((await c.get(f"{BASE}/plans/{plan['id']}/results")).json())


async def test_unknown_plan_and_items(ctx):
    async with app_client(["bundle_export", "bundle_import"], ctx=ctx, user="admin") as c:
        assert (await c.get(f"{BASE}/plans/not-a-uuid")).status_code == 404
        plan = (await c.post(f"{BASE}/plans", files=_files(make_bundle()))).json()
        r = await c.post(f"{BASE}/plans/{plan['id']}/apply", json={"item_ids": ["nope"]})
        assert r.status_code == 422


async def test_push_creates_plan_on_remote(ctx, db, monkeypatch):
    monkeypatch.setenv("PROD_TOKEN", "tok")
    # source side: an export exists in history, environment 'prod' registered
    src_db = MemDb()
    import uuid

    eid = uuid.uuid4()
    blob = make_bundle()
    src_db.exports[eid] = {"id": eid, "created_at": None, "sha256": "x", "blob": blob}
    envs = {
        "prod": {
            "name": "prod",
            "api_url": "http://prod-api",
            "token_env": "PROD_TOKEN",
            "is_local": False,
            "air_gapped": False,
        },
        "dev": {"name": "dev", "api_url": "http://x", "token_env": None, "is_local": True, "air_gapped": False},
        "gap": {"name": "gap", "api_url": "http://g", "token_env": None, "is_local": False, "air_gapped": True},
    }

    class Envs:
        async def get(self, name):
            return envs.get(name)

    src = make_ctx(db=src_db, admins="admin", env="dev")
    src.registry.register("service", "environments", Envs())
    remote_db = ctx.db

    async with app_client(["bundle_export", "bundle_import"], ctx=ctx, user="admin") as remote:
        seen = {}

        def factory():
            def handler_transport():
                return httpx.ASGITransport(app=remote.app)

            class Rec(httpx.AsyncBaseTransport):
                async def handle_async_request(self, request):
                    seen["auth"] = request.headers.get("authorization")
                    seen["url"] = str(request.url)
                    return await handler_transport().handle_async_request(request)

            return httpx.AsyncClient(transport=Rec(), headers={"X-Console-User": "admin"})

        monkeypatch.setattr(service, "http_client", factory)
        async with app_client(["bundle_export", "bundle_import"], ctx=src, user="admin") as c:
            r = await c.post(f"{BASE}/push", json={"export_id": str(eid), "env": "prod"})
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["env"] == "prod" and body["remote_plan_id"] and "tok" not in r.text
            assert seen["auth"] == "Bearer tok" and seen["url"] == "http://prod-api/api/v1/bundle_import/plans"
            assert len(remote_db.plans) == 1  # the plan now exists on the remote
            assert (await c.post(f"{BASE}/push", json={"export_id": str(eid), "env": "dev"})).status_code == 422
            assert (await c.post(f"{BASE}/push", json={"export_id": str(eid), "env": "gap"})).status_code == 409
            assert (await c.post(f"{BASE}/push", json={"export_id": str(eid), "env": "nope"})).status_code == 404
            assert (
                await c.post(f"{BASE}/push", json={"export_id": str(uuid.uuid4()), "env": "prod"})
            ).status_code == 404
            monkeypatch.delenv("PROD_TOKEN")
            assert (await c.post(f"{BASE}/push", json={"export_id": str(eid), "env": "prod"})).status_code == 422


async def test_push_remote_rejects_tampered(ctx, monkeypatch):
    import uuid

    eid = uuid.uuid4()
    src_db = MemDb()
    src_db.exports[eid] = {"id": eid, "created_at": None, "sha256": "x", "blob": _tamper(make_bundle())}

    class Envs:
        async def get(self, name):
            return {"name": name, "api_url": "http://r", "token_env": None, "is_local": False, "air_gapped": False}

    src = make_ctx(db=src_db, admins="admin", env="dev")
    src.registry.register("service", "environments", Envs())
    async with app_client(["bundle_export", "bundle_import"], ctx=ctx, user="admin") as remote:
        monkeypatch.setattr(
            service,
            "http_client",
            lambda: httpx.AsyncClient(
                transport=httpx.ASGITransport(app=remote.app), headers={"X-Console-User": "admin"}
            ),
        )
        async with app_client(["bundle_export", "bundle_import"], ctx=src, user="admin") as c:
            r = await c.post(f"{BASE}/push", json={"export_id": str(eid), "env": "prod"})
            assert r.status_code == 502 and "400" in r.json()["detail"]
        assert ctx.db.plans == {}


def test_order_ddl_tables_before_views_and_views_after_their_views():
    from console_api.core.bundles import PlanItem

    def mk(name, kind, sql=""):
        return PlanItem(f"ddl/{name}.sql", "ddl", kind, name, "create", payload={"sql": [sql]})

    items = [
        mk("c.s.a_view2", "view", "CREATE VIEW c.s.a_view2 AS SELECT * FROM c.s.b_view1"),
        mk("c.s.b_view1", "view", "CREATE VIEW c.s.b_view1 AS SELECT * FROM c.s.z_tbl"),
        mk("c.s.z_tbl", "table", "CREATE TABLE c.s.z_tbl (id bigint)"),
    ]
    assert [i.name for i in service.order_ddl(items)] == ["c.s.z_tbl", "c.s.b_view1", "c.s.a_view2"]
