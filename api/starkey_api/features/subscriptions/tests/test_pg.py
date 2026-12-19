import pytest

from starkey_api.features.subscriptions import service
from starkey_api.testing import make_ctx

T, V = "iceberg.s.t", "iceberg.s.v"


class Lineage:
    async def downstream(self, fqn, depth=5):
        return [{"fqn": V, "kind": "view", "distance": 1, "path": [T, V]}] if fqn == T else []


class Notify:
    def __init__(self):
        self.sent = []

    async def send(self, **kw):
        self.sent.append(kw)
        return [1]


@pytest.mark.pg_features("subscriptions")
async def test_real_db_once_and_deleted_silent(pg_db):
    ctx = make_ctx(db=pg_db)
    n = Notify()
    ctx.registry.register("service", "lineage", Lineage())
    ctx.registry.register("service", "notify", n)
    row = await pg_db.fetchrow(
        "INSERT INTO subscriptions_subs (subject_fqn, subscriber) VALUES (%s, 'u') RETURNING id", V
    )
    evt = {"id": 5, "fqn": T, "kind": "write_failed", "severity": "warning", "detail": {"error": "boom"}}
    assert await service.on_incident_opened(ctx, evt) == [row["id"]]
    assert await service.on_incident_opened(ctx, evt) == []
    assert await service.on_incident_resolved(ctx, evt) == [row["id"]]
    await pg_db.execute("DELETE FROM subscriptions_subs WHERE id = %s", row["id"])
    assert await service.on_incident_opened(ctx, {**evt, "id": 6}) == []
    assert len(n.sent) == 2
