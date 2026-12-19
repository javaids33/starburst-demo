"""Acceptance against real Postgres (skipped without STARKEY_TEST_DATABASE_URL)."""

from datetime import UTC, datetime

import pytest

from starkey_api.features.gov_owner_inference.service import process_once
from starkey_api.features.gov_tags import FEATURE as GOV_TAGS
from starkey_api.features.gov_tags.service import GovTagsService
from starkey_api.testing import make_ctx

pytestmark = pytest.mark.pg_features("gov_owner_inference", "gov_tags")

NOW = datetime.now(UTC)
TABLE = "iceberg.demo.orders"
OTHER = "iceberg.demo.invoices"


async def _event(db, qid, user, *, out, state="FINISHED", seq=None):
    await db.execute(
        "INSERT INTO query_events (query_id, user_name, state, query_type, output_table, end_time, completed_seq, "
        "groups, source) VALUES (%s,%s,%s,'INSERT',%s,%s,%s,'{grp-a}','cli')",
        qid,
        user,
        state,
        out,
        NOW,
        seq,
    )


async def _pending_owner(db, fqn):
    return await db.fetch(
        "SELECT value, confidence, source FROM gov_tags_suggestions WHERE fqn=%s AND field='contact.owner' "
        "AND status='pending'",
        fqn,
    )


async def _ctx_with_gov(pg_db):
    ctx = make_ctx(db=pg_db)
    await GOV_TAGS.on_startup(ctx)
    return ctx


async def test_insert_by_alice_yields_pending_owner_confidence_one(pg_db):
    # created-only (no completed_seq) and non-FINISHED events are ignored
    await _event(pg_db, "q1", "alice", out=TABLE, state="RUNNING", seq=None)
    await _event(pg_db, "q2", "bob", out=None, state="FINISHED", seq=2)
    await _event(pg_db, "q3", "alice", out=TABLE, state="FINISHED", seq=3)
    ctx = await _ctx_with_gov(pg_db)
    await process_once(ctx)
    owners = await _pending_owner(pg_db, TABLE)
    assert len(owners) == 1
    assert owners[0]["value"] == "alice"
    assert owners[0]["confidence"] == 1.0
    assert owners[0]["source"] == "inferred"


async def test_manual_owner_suppresses_suggestion(pg_db):
    ctx = await _ctx_with_gov(pg_db)
    gov = GovTagsService(ctx)
    await gov.set_contacts(TABLE, {"owner": "carol"}, source="manual", actor="admin")
    await _event(pg_db, "q9", "alice", out=TABLE, seq=9)
    await process_once(ctx)
    assert await _pending_owner(pg_db, TABLE) == []


async def test_accept_sets_contact_source_inferred(pg_db):
    await _event(pg_db, "q20", "alice", out=OTHER, seq=20)
    ctx = await _ctx_with_gov(pg_db)
    await process_once(ctx)
    gov = GovTagsService(ctx)
    sid = await pg_db.fetchval(
        "SELECT id FROM gov_tags_suggestions WHERE fqn=%s AND field='contact.owner' AND status='pending'", OTHER
    )
    assert sid is not None
    res = await gov.accept_suggestion(sid, "admin")
    assert res["applied"] is True
    c = await gov.get_contacts(OTHER)
    assert c["owner"] == "alice"
    assert c["source"] == "inferred"
