"""deps: header vs session identity, is_admin, require_admin, effective_run_as."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from starkey_api.core.deps import User, current_user, effective_run_as, is_admin, require_admin
from starkey_api.core.settings import Settings
from starkey_api.testing import app_client, make_ctx

FEATURE_SRC = """
from fastapi import Depends
from starkey_api.core.deps import current_user, require_admin

router = APIRouter()

@router.get("/me")
async def me(user=Depends(current_user)):
    return {"user": str(user), "roles": list(getattr(user, "roles", ()))}

@router.post("/danger", dependencies=[Depends(require_admin)])
async def danger():
    return {"ok": True}

FEATURE = Feature(id="who", title="Who", router=router)
"""


async def test_header_mode(feature_pkg):
    pkg = feature_pkg({"who": FEATURE_SRC})
    async with app_client(["who"], package=pkg, admins="root,alice") as client:
        assert (await client.get("/api/v1/who/me")).json()["user"] == "anonymous"
        r = await client.get("/api/v1/who/me", headers={"X-Starkey-User": "bob"})
        assert r.json()["user"] == "bob"
        assert (await client.post("/api/v1/who/danger", headers={"X-Starkey-User": "bob"})).status_code == 403
        assert (await client.post("/api/v1/who/danger", headers={"X-Starkey-User": "alice"})).status_code == 200
        assert (await client.post("/api/v1/who/danger")).status_code == 403


async def test_session_mode_uses_authn_resolver(feature_pkg):
    pkg = feature_pkg({"who": FEATURE_SRC})
    ctx = make_ctx(auth_mode="session", admins="")

    async def resolver(request: Request):
        tok = request.cookies.get("starkey_session")
        if tok == "carol":
            return {"user": "carol", "roles": ["admin"]}
        if tok == "dave":
            return "dave"
        raise HTTPException(401, "not authenticated")

    async with app_client(["who"], package=pkg, ctx=ctx) as client:
        # no resolver installed yet -> fail closed
        assert (await client.get("/api/v1/who/me")).status_code == 503
        ctx.registry.register("authn", "session", resolver)
        assert (await client.get("/api/v1/who/me")).status_code == 401
        # header is ignored in session mode
        r = await client.get("/api/v1/who/me", headers={"X-Starkey-User": "admin"})
        assert r.status_code == 401
        r = await client.get("/api/v1/who/me", headers={"Cookie": "starkey_session=carol"})
        assert r.json() == {"user": "carol", "roles": ["admin"]}
        assert (await client.post("/api/v1/who/danger", headers={"Cookie": "starkey_session=carol"})).status_code == 200
        assert (await client.post("/api/v1/who/danger", headers={"Cookie": "starkey_session=dave"})).status_code == 403


def test_is_admin_and_effective_run_as():
    s = Settings(admins="root, alice")
    assert is_admin("alice", s) and is_admin("root", s)
    assert not is_admin("bob", s) and not is_admin("", s) and not is_admin(None, s)
    assert is_admin(User("bob", ["admin"]), s)
    assert not is_admin(User("bob", ["user"]), s)
    assert effective_run_as("alice", "svc_etl", s) == "svc_etl"
    assert effective_run_as("bob", "svc_etl", s) == "bob"
    assert effective_run_as("alice", None, s) == "alice"
    assert effective_run_as(User("bob", ["admin"]), "x", s) == "x"


def test_user_is_a_str():
    u = User("erin", ("admin",))
    assert u == "erin" and isinstance(u, str) and u.name == "erin" and u.roles == ("admin",)
    assert {"erin": 1}[u] == 1


async def test_require_admin_used_as_dependency_object():
    # require_admin/current_user are plain dependencies usable with Depends()
    assert callable(require_admin) and callable(current_user)
    assert Depends(require_admin).dependency is require_admin
