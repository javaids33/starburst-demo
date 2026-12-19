"""Loader: isolation, missing deps, topo order, cycles, disabled features, root aliases, feature guard."""

from __future__ import annotations

from starkey_api.core.loader import FeatureState, discover, topo_order
from starkey_api.testing import FakeDb, app_client, make_ctx


def _states(**deps: tuple[list[str], list[str]]) -> dict[str, FeatureState]:
    return {k: FeatureState(id=k, title=k, requires=r, optional=o) for k, (r, o) in deps.items()}


def test_topo_alphabetical_tiebreak_and_requires():
    st = _states(b=(["a"], []), a=([], []), c=([], []), z=([], []), d=([], ["z"]))
    order = topo_order(st)
    assert order == ["a", "b", "c", "z", "d"]


def test_topo_optional_is_ordering_only():
    st = _states(a=([], ["missing", "b"]), b=([], []))
    assert topo_order(st) == ["b", "a"]


def test_topo_cycle_members_failed_others_ordered():
    st = _states(a=(["b"], []), b=(["a"], []), c=([], []), d=(["d"], []), e=([], ["a"]))
    order = topo_order(st)
    assert order == ["c", "e"]
    assert st["a"].status == st["b"].status == st["d"].status == "failed"
    assert "dependency cycle" in st["a"].error
    assert st["c"].status == "pending"


def test_topo_optional_cycle_is_dropped_not_failed():
    # schedules lists its targets as optional; targets list schedules as optional (wave 2: dags, quality_checks)
    st = _states(
        schedules=([], ["dags", "quality_checks", "jobs"]),
        dags=(["jobs"], ["schedules"]),
        quality_checks=([], ["schedules"]),
        jobs=([], []),
        mixed=(["schedules"], []),
    )
    order = topo_order(st)
    assert all(s.status == "pending" for s in st.values())
    assert sorted(order) == sorted(st)
    assert order.index("jobs") < order.index("dags")
    assert order.index("jobs") < order.index("schedules") < order.index("mixed")


def test_discover_import_error_isolated(feature_pkg, simple_feature):
    pkg = feature_pkg(
        {
            "good": simple_feature("good"),
            "broken": "raise RuntimeError('boom at import')\n",
            "nofeature": "X = 1\n",
            "wrongid": "FEATURE = Feature(id='other', title='x')\n",
        }
    )
    st = discover(pkg)
    assert st["good"].feature is not None and st["good"].title == "GOOD"
    assert st["broken"].status == "failed" and "boom at import" in st["broken"].error
    assert st["nofeature"].status == "failed"
    assert st["wrongid"].status == "failed" and "directory name" in st["wrongid"].error


def test_discover_disabled_and_only(feature_pkg, simple_feature):
    pkg = feature_pkg({"a": simple_feature("a"), "b": simple_feature("b"), "c": simple_feature("c")})
    st = discover(pkg, disabled=["b"])
    assert st["b"].status == "disabled" and st["b"].feature is None
    st2 = discover(pkg, only=["a"])
    assert list(st2) == ["a"]


async def test_load_order_isolation_missing_dependency(feature_pkg, simple_feature, startup_order):
    pkg = feature_pkg(
        {
            "a": simple_feature("a"),
            "b": simple_feature("b", requires=["a"]),  # alphabetically first among dependents of a
            "aa": simple_feature("aa", requires=["b"]),  # sorts before b, but must start after it
            "broken": "raise ImportError('nope')\n",
            "needs_missing": simple_feature("needs_missing", requires=["missing"]),
            "needs_broken": simple_feature("needs_broken", requires=["broken"]),
            "needs_disabled": simple_feature("needs_disabled", requires=["off"]),
            "off": simple_feature("off"),
            "bad_startup": simple_feature("bad_startup", extra="async def startup(ctx):\n    raise ValueError('x')\n"),
            "after_bad": simple_feature("after_bad", requires=["bad_startup"]),
        }
    )
    ctx = make_ctx(db=FakeDb(), disabled_features="off")
    from starkey_api.main import create_app

    app = create_app(ctx=ctx, package=pkg, start_workers=False)
    startup_order.clear()
    async with app.router.lifespan_context(app):
        st = app.state.features
        assert st["a"].status == "ok"
        assert st["b"].status == "ok"
        assert st["aa"].status == "ok"
        assert startup_order.index("a") < startup_order.index("b") < startup_order.index("aa")
        assert st["broken"].status == "failed"
        assert st["needs_missing"].status == "failed" and st["needs_missing"].error == "missing dependency: missing"
        assert st["needs_broken"].error == "missing dependency: broken"
        assert st["off"].status == "disabled"
        assert st["needs_disabled"].error == "missing dependency: off"
        assert st["bad_startup"].status == "failed" and "on_startup failed" in st["bad_startup"].error
        assert st["after_bad"].error == "missing dependency: bad_startup"


async def test_features_endpoint_and_root_aliases(feature_pkg, simple_feature):
    slash_root = """
router = APIRouter()

@router.get("/")
async def root():
    return {"feature": "slashy"}

@router.get("/items/{item}")
async def item(item: str):
    return {"item": item}

FEATURE = Feature(id="slashy", title="Slashy", router=router)
"""
    pkg = feature_pkg(
        {
            "x": simple_feature("x"),
            "slashy": slash_root,
            "broken": "raise RuntimeError('kaput')\n",
        }
    )
    async with app_client(["x", "slashy", "broken"], package=pkg) as client:
        for path in ("/api/v1/x", "/api/v1/x/", "/api/v1/slashy", "/api/v1/slashy/"):
            r = await client.get(path)
            assert r.status_code == 200, (path, r.status_code, r.text)
        assert (await client.get("/api/v1/x")).json() == {"feature": "x"}
        assert (await client.get("/api/v1/slashy/items/7")).json() == {"item": "7"}
        # non-root paths are not aliased, and no redirects are issued
        assert (await client.get("/api/v1/slashy/items/7/")).status_code == 404
        assert (await client.get("/api/v1/nope")).status_code == 404

        feats = (await client.get("/api/v1/features")).json()
        by_id = {f["id"]: f for f in feats}
        assert by_id["x"] == {"id": "x", "title": "X", "status": "ok", "error": None, "requires": []}
        assert by_id["broken"]["status"] == "failed" and "kaput" in by_id["broken"]["error"]
        assert [f["id"] for f in feats] == sorted(by_id)


async def test_failed_on_startup_routes_return_503(feature_pkg, simple_feature):
    pkg = feature_pkg({"bad": simple_feature("bad", extra="async def startup(ctx):\n    raise ValueError('no')\n")})
    async with app_client(["bad"], package=pkg) as client:
        r = await client.get("/api/v1/bad")
        assert r.status_code == 503
        assert "failed" in r.json()["detail"]


async def test_on_startup_can_register_and_subscribe(feature_pkg):
    src = """
router = APIRouter()

async def startup(ctx):
    ctx.registry.register("service", "svc", {"hello": "world"})
    ctx.bus.subscribe("catalog.changed")

FEATURE = Feature(id="svc", title="Svc", router=router, on_startup=startup)
"""
    pkg = feature_pkg({"svc": src})
    async with app_client(["svc"], package=pkg) as client:
        assert client.ctx.registry.get("service", "svc") == {"hello": "world"}
        assert client.ctx.bus.subscriber_count("catalog.changed") == 1
