"""Unit tests for gov_comment_sync with a stub gov_tags service, FakeTrino and FakeDb."""

from __future__ import annotations

import asyncio

from console_api.core import comments
from console_api.features.gov_comment_sync.service import (
    CommentSync,
    desired_tail,
    enabled_for,
    tail_key_for_event,
)
from console_api.features.gov_comment_sync.worker import flush
from console_api.testing import FakeDb, FakeTrino, app_client, make_ctx

FQN = "iceberg.demo.t"


class StubTags:
    def __init__(self):
        self.tags: dict[str, dict[str, dict]] = {}
        self.contacts: dict[str, dict] = {}

    async def get_tags(self, fqn):
        return [{"key": k, **v} for k, v in self.tags.get(fqn, {}).items()]

    async def get_contacts(self, fqn):
        return {"fqn": fqn, **self.contacts.get(fqn, {})}

    async def set_contacts(self, fqn, fields, source="manual", actor=None):
        self.contacts.setdefault(fqn, {}).update(fields)
        return await self.get_contacts(fqn)

    async def set_tag(self, fqn, key, value, source="manual", actor=None, confidence=None):
        cur = self.tags.setdefault(fqn, {}).get(key)
        if cur and cur["source"] == "manual" and source != "manual":
            return False
        self.tags[fqn][key] = {"value": value, "source": source}
        return True


def _setup(comment="human text", enabled=True, tags=None):
    db = FakeDb().when(r"FROM gov_comment_sync_settings", [{"fqn": FQN, "enabled": True}] if enabled else [])
    trino = FakeTrino()
    trino.when(r"information_schema\.tables", ["t"], [["BASE TABLE"]])
    trino.when(r"system\.metadata\.table_comments", ["c"], [[comment]])
    ctx = make_ctx(db=db, trino=trino)
    tags = tags or StubTags()
    ctx.registry.register("service", "gov_tags", tags)
    return ctx, trino, tags


def _comments(trino):
    return [c["sql"] for c in trino.calls if c["sql"].startswith("COMMENT")]


def test_pure_helpers():
    assert desired_tail([{"key": "sensitivity", "value": "pii"}, {"key": "domain", "value": "fin"}],
                        {"owner": "alice", "team": None}) == {"owner": "alice", "sensitivity": "pii",
                                                              "tag.domain": "fin"}
    assert enabled_for("a.b.c", {"a.b": True, "*": False}) is True
    assert enabled_for("a.b.c", {"a.b.c": False, "a": True}) is False
    assert enabled_for("a.b.c", {"*": True}) is True and enabled_for("a.b.c", {}) is False
    assert tail_key_for_event("contact.owner") == "owner" and tail_key_for_event("x") == "tag.x"


async def test_export_preserves_human_text_and_foreign_keys():
    existing = comments.merge_tail("human text", {"managed_mv": {"a": 1}, "last_refreshed": "2026-01-01T00:00:00Z"})
    ctx, trino, tags = _setup(existing)
    tags.contacts[FQN] = {"owner": "alice"}
    res = await CommentSync(ctx).export_fqn(FQN)
    assert res["action"] == "updated"
    (sql,) = _comments(trino)
    assert sql.startswith('COMMENT ON TABLE "iceberg"."demo"."t" IS ')
    text, tail = comments.split_tail(res["comment"])
    assert text == "human text"
    assert tail["owner"] == "alice" and tail["managed_mv"] == {"a": 1}
    assert tail["last_refreshed"] == "2026-01-01T00:00:00Z"


async def test_export_noop_when_unchanged():
    existing = comments.merge_tail("hello", {"owner": "alice"})
    ctx, trino, tags = _setup(existing)
    tags.contacts[FQN] = {"owner": "alice"}
    res = await CommentSync(ctx).export_fqn(FQN)
    assert res["action"] == "noop" and _comments(trino) == []


async def test_export_disabled_and_catalog_schema_skipped():
    ctx, trino, _ = _setup(enabled=False)
    assert (await CommentSync(ctx).export_fqn(FQN))["reason"] == "disabled"
    assert (await CommentSync(ctx).export_fqn("iceberg.demo"))["action"] == "skipped"
    assert (await CommentSync(ctx).export_fqn("iceberg"))["action"] == "skipped"
    assert _comments(trino) == []


async def test_export_removes_only_hinted_keys():
    existing = comments.merge_tail("x", {"owner": "alice", "team": "t1"})
    ctx, trino, tags = _setup(existing)
    tags.contacts[FQN] = {"team": "t1"}
    # without a hint nothing is removed (owner may be an external, not-yet-imported tail)
    assert (await CommentSync(ctx).export_fqn(FQN))["action"] == "noop"
    res = await CommentSync(ctx).export_fqn(FQN, removed={"owner"})
    assert comments.split_tail(res["comment"])[1] == {"team": "t1"}


async def test_column_and_view_statements():
    ctx, trino, tags = _setup()
    trino.when(r"information_schema\.tables", ["t"], [["VIEW"]])
    trino.when(r"information_schema\.columns WHERE", ["c"], [[None]])
    ctx.db.when(r"FROM gov_comment_sync_settings", [{"fqn": "*", "enabled": True}])
    tags.tags["iceberg.demo.t.c1"] = {"sensitivity": {"value": "pii", "source": "manual"}}
    res = await CommentSync(ctx).export_fqn("iceberg.demo.t.c1")
    assert res["action"] == "updated"
    assert _comments(trino)[0].startswith('COMMENT ON COLUMN "iceberg"."demo"."t"."c1" IS ')
    tags.contacts[FQN] = {"owner": "bob"}
    await CommentSync(ctx).export_fqn(FQN)
    assert _comments(trino)[1].startswith('COMMENT ON VIEW "iceberg"."demo"."t" IS ')


async def test_import_fills_gaps_never_overwrites():
    ctx, _, tags = _setup()
    tags.tags[FQN] = {"sensitivity": {"value": "public", "source": "manual"}}
    tags.contacts[FQN] = {"team": "mine"}
    got = await CommentSync(ctx).import_tail(
        FQN, {"owner": "ext", "team": "other", "sensitivity": "pii", "tag.domain": "fin", "managed_mv": {}})
    assert sorted(got) == ["owner", "tag.domain"]
    assert tags.contacts[FQN] == {"team": "mine", "owner": "ext"}
    assert tags.tags[FQN]["sensitivity"]["value"] == "public"
    assert tags.tags[FQN]["domain"] == {"value": "fin", "source": "imported"}


async def test_sync_imports_external_tail_then_exports_and_is_idempotent():
    ext = comments.merge_tail("note", {"owner": "ext"})
    ctx, trino, tags = _setup(ext)
    trino.when(r"strpos\(comment.*table_comments|table_comments.*strpos", ["s", "t", "c"], [["demo", "t", ext]])
    trino.when(r"information_schema\.columns.*strpos", ["s", "t", "c", "cm"], [])
    tags.tags[FQN] = {"sensitivity": {"value": "pii", "source": "manual"}}
    out = await CommentSync(ctx).sync()
    assert out["imported"] == {FQN: ["owner"]}
    assert tags.contacts[FQN]["owner"] == "ext"
    text, tail = comments.split_tail(out["results"][0]["comment"])
    assert text == "note" and tail == {"owner": "ext", "sensitivity": "pii"}
    # rerun with the comment now equal to the merged one: no COMMENT statement
    done = out["results"][0]["comment"]
    trino.when(r"system\.metadata\.table_comments WHERE catalog_name = 'iceberg' AND schema_name = 'demo'",
               ["c"], [[done]])
    trino.when(r"strpos\(comment.*table_comments|table_comments.*strpos", ["s", "t", "c"], [["demo", "t", done]])
    n = len(_comments(trino))
    out2 = await CommentSync(ctx).sync()
    assert out2["counts"] == {"noop": 1} and len(_comments(trino)) == n


async def test_drift_reports_differences():
    ctx, trino, tags = _setup()
    tail_comment = comments.merge_tail("x", {"owner": "old"})
    trino.when(r"table_comments.*strpos", ["s", "t", "c"], [["demo", "t", tail_comment]])
    trino.when(r"information_schema\.columns.*strpos", ["s", "t", "c", "cm"], [])
    ctx.db.when(r"gov_tags_effective_v", [{"fqn": FQN}])
    tags.contacts[FQN] = {"owner": "new"}
    items = await CommentSync(ctx).drift()
    assert items == [{"fqn": FQN, "differences": [{"key": "owner", "comment": "old", "console": "new"}]}]


async def test_worker_flush_debounces():
    ctx, trino, tags = _setup("x")
    tags.contacts[FQN] = {"owner": "a"}
    svc = CommentSync(ctx)
    pending = {FQN: (100.0, {"owner"})}
    assert await flush(svc, pending, 99.0) == 0 and _comments(trino) == []
    assert await flush(svc, pending, 101.0) == 1 and len(_comments(trino)) == 1 and not pending


async def test_api_settings_sync_admin_guard():
    db = FakeDb().when(r"FROM gov_comment_sync_settings", [{"fqn": "*", "enabled": False}])
    async with app_client(["gov_tags", "gov_comment_sync"], db=db, user="bob", admins="alice") as c:
        r = await c.get("/api/v1/gov_comment_sync/settings")
        assert r.status_code == 200 and r.json()["default_enabled"] is False
        assert (await c.put("/api/v1/gov_comment_sync/settings", json={"enabled": True})).status_code == 403
        assert (await c.post("/api/v1/gov_comment_sync/sync")).status_code == 403
        assert (await c.get("/api/v1/gov_comment_sync/drift")).status_code == 200
    async with app_client(["gov_tags", "gov_comment_sync"], db=db, user="alice", admins="alice") as c:
        r = await c.put("/api/v1/gov_comment_sync/settings", json={"enabled": True, "fqn": "Iceberg.Demo.T"})
        assert r.status_code == 200 and r.json()["fqn"] == FQN
        assert db.calls(r"INSERT INTO gov_comment_sync_settings")[0][1][:2] == (FQN, True)
        bad = await c.put("/api/v1/gov_comment_sync/settings", json={"enabled": True, "fqn": "a..b"})
        assert bad.status_code == 422


async def test_worker_subscribes_and_debounces_events():
    from console_api.features.gov_comment_sync.worker import run

    ctx, trino, tags = _setup("x")
    tags.contacts[FQN] = {"owner": "a"}
    task = asyncio.create_task(run(ctx, debounce_s=0.05))
    await asyncio.sleep(0.05)
    for _ in range(3):
        ctx.bus.publish("tag.changed", {"fqn": FQN, "key": "contact.owner"})
    await asyncio.sleep(1.5)
    task.cancel()
    assert len(_comments(trino)) == 1
