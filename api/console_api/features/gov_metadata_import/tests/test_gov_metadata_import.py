from __future__ import annotations

import httpx
import pytest
import yaml
from fastapi import FastAPI

from console_api.core.bundles import dump_json
from console_api.features.gov_metadata_import.bundle import BUNDLE_PATH, GovTagsExportProvider
from console_api.features.gov_metadata_import.router import router
from console_api.features.gov_metadata_import.service import (
    ParseError,
    canonical_fqn,
    export_rows,
    normalize_row,
    parse_document,
    resolve_format,
    run_import,
    to_csv,
    to_yaml,
)
from console_api.testing import FakeDb, make_ctx

CONTACT = ("owner", "team", "oncall", "support_channel")


class FakeGovTags:
    """In-memory stand-in for the gov_tags service with the same manual-protection rules."""

    def __init__(self) -> None:
        self.contacts: dict[str, dict] = {}
        self.tags: dict[tuple[str, str], dict] = {}
        self.writes: list[tuple] = []

    async def get_contacts(self, fqn):
        row = self.contacts.get(fqn)
        if row:
            return dict(row)
        return {"fqn": fqn, **{f: None for f in CONTACT}, "source": None}

    async def get_tags(self, fqn):
        return [
            {"fqn": fqn, "key": k, "value": v["value"], "source": v["source"]}
            for (f, k), v in sorted(self.tags.items())
            if f == fqn
        ]

    async def set_contacts(self, fqn, fields, source="manual", actor=None):
        self.writes.append(("contacts", fqn, dict(fields), source))
        cur = await self.get_contacts(fqn)
        manual = cur.get("source") == "manual"
        row = {"fqn": fqn, **{f: cur.get(f) for f in CONTACT}}
        for f, v in fields.items():
            if source != "manual" and manual and cur.get(f) not in (None, ""):
                continue
            row[f] = v
        row["source"] = "manual" if (source == "manual" or manual) else source
        self.contacts[fqn] = row
        return row

    async def set_tag(self, fqn, key, value, source="manual", actor=None, confidence=None):
        self.writes.append(("tag", fqn, key, value, source))
        cur = self.tags.get((fqn, key))
        if cur and cur["source"] == "manual" and source != "manual":
            return False
        self.tags[(fqn, key)] = {"value": value, "source": source}
        return True


def make_env():
    """(ctx, fake gov_tags, FakeDb) where export SQL reads the fake's current state."""
    fake = FakeGovTags()
    db = FakeDb()
    db.when(r"FROM gov_tags_contacts", lambda sql, args: [dict(r) for r in fake.contacts.values()])
    db.when(
        r"FROM gov_tags_tags",
        lambda sql, args: [{"fqn": f, "key": k, "value": v["value"]} for (f, k), v in sorted(fake.tags.items())],
    )
    ctx = make_ctx(db=db)
    ctx.registry.register("service", "gov_tags", fake)
    return ctx, fake, db


def run(ctx, data: bytes, fmt: str, **kw):
    kw.setdefault("dry_run", False)
    kw.setdefault("overwrite", False)
    return run_import(ctx, data, fmt=fmt, actor="alice", **kw)


# ---------------------------------------------------------------- parsing and validation


def test_canonical_fqn_and_format_resolution():
    assert canonical_fqn(" Iceberg.Demo.T ") == "iceberg.demo.t"
    for bad in ("", "a..b", "a.b.c.d.e", 'a."b', "a b.c"):
        with pytest.raises(ValueError):
            canonical_fqn(bad)
    assert resolve_format(None, "x.YML") == "yaml"
    assert resolve_format("csv", "x.txt") == "csv"
    with pytest.raises(ParseError):
        resolve_format(None, "x.json")


def test_normalize_row_rules():
    row, err = normalize_row({"fqn": "c.s.t", "owner": " bob ", "team": "", "tags": {"sensitivity": "pii", "x": None}})
    assert err is None
    assert row == {
        "fqn": "c.s.t",
        "owner": "bob",
        "team": None,
        "oncall": None,
        "support_channel": None,
        "tags": {"sensitivity": "pii"},
    }
    assert normalize_row({"fqn": "c.s.t", "tags": {"sensitivity": "secret"}})[1].startswith("sensitivity must be")
    assert normalize_row({"fqn": "c.s.t", "colour": "red"})[1].startswith("unknown field")
    assert normalize_row({"owner": "x"})[1] == "fqn is required"
    assert normalize_row({"fqn": "c.s.t", "owner": ["a"]})[1] == "owner must be a single value"


def test_yaml_line_numbers_and_row_errors():
    text = "- fqn: c.s.a\n  owner: x\n- fqn: c.s..bad\n  owner: y\n- fqn: c.s.c\n  owner: z\n"
    cands = parse_document("yaml", text.encode())
    assert [line for line, _ in cands] == [1, 3, 5]
    assert normalize_row(cands[1][1])[1].startswith("invalid fqn")


def test_csv_parsing_with_tag_columns():
    data = b"fqn,owner,team,tag.sensitivity\nc.s.a,alice,data-eng,pii\n\nc.s.b,,,\n"
    cands = parse_document("csv", data)
    assert len(cands) == 2  # blank line skipped
    row, err = normalize_row(cands[0][1])
    assert err is None and row["tags"] == {"sensitivity": "pii"} and row["owner"] == "alice"


def test_csv_requires_fqn_and_rejects_unknown_columns():
    with pytest.raises(ParseError, match="fqn"):
        parse_document("csv", b"owner\nalice\n")
    with pytest.raises(ParseError, match="unknown CSV column"):
        parse_document("csv", b"fqn,colour\nc.s.a,red\n")


def test_invalid_yaml_and_empty_file_are_file_errors():
    with pytest.raises(ParseError, match="invalid YAML"):
        parse_document("yaml", b"- fqn: [unclosed\n")
    with pytest.raises(ParseError, match="empty"):
        parse_document("yaml", b"")


def test_data_product_yaml_expands_tables():
    doc = (
        "name: orders\nowner: alice\nteam: data-eng\ntags:\n  domain: sales\n"
        "tables:\n  - iceberg.sales.orders\n  - fqn: iceberg.sales.items\n    owner: bob\n    tags:\n      tier: gold\n"
    )
    cands = parse_document("yaml", doc.encode())
    rows = [normalize_row(r)[0] for _, r in cands]
    assert rows[0]["fqn"] == "iceberg.sales.orders" and rows[0]["owner"] == "alice" and rows[0]["team"] == "data-eng"
    assert rows[0]["tags"] == {"domain": "sales"}
    assert rows[1]["owner"] == "bob" and rows[1]["team"] == "data-eng"
    assert rows[1]["tags"] == {"domain": "sales", "tier": "gold"}


# ---------------------------------------------------------------- import behaviour


async def test_dry_run_writes_nothing():
    ctx, fake, _ = make_env()
    report = await run(ctx, b"- fqn: c.s.a\n  owner: alice\n", "yaml", dry_run=True)
    assert report["created"] == 1 and report["errors"] == []
    assert fake.writes == [] and fake.contacts == {}


async def test_manual_owner_skipped_unless_overwrite():
    ctx, fake, _ = make_env()
    fake.contacts["c.s.a"] = {
        "fqn": "c.s.a",
        "owner": "alice",
        "team": None,
        "oncall": None,
        "support_channel": None,
        "source": "manual",
    }
    data = b"- fqn: c.s.a\n  owner: bob\n  team: data-eng\n"
    report = await run(ctx, data, "yaml")
    assert report["updated"] == 1 and report["skipped"] == 0
    assert report["rows"][0]["protected"] == ["owner"]
    assert fake.contacts["c.s.a"]["owner"] == "alice"
    assert fake.contacts["c.s.a"]["team"] == "data-eng"

    report = await run(ctx, b"- fqn: c.s.a\n  owner: bob\n", "yaml")
    assert report["skipped"] == 1 and report["rows"][0]["outcome"] == "skipped"
    assert fake.contacts["c.s.a"]["owner"] == "alice"

    report = await run(ctx, b"- fqn: c.s.a\n  owner: bob\n", "yaml", overwrite=True)
    assert report["updated"] == 1
    assert fake.contacts["c.s.a"]["owner"] == "bob"


async def test_bad_row_is_reported_and_does_not_abort():
    ctx, fake, _ = make_env()
    data = (
        b"fqn,owner,tag.sensitivity\n"
        b"c.s.good,alice,pii\n"
        b"c..bad,bob,\n"
        b"c.s.also_good,carol,secret\n"
        b"c.s.last,dan,internal\n"
    )
    report = await run(ctx, data, "csv")
    assert report["created"] == 2
    assert [e["line"] for e in report["errors"]] == [3, 4]
    assert "invalid fqn" in report["errors"][0]["message"]
    assert "sensitivity" in report["errors"][1]["message"]
    assert "c.s.last" in fake.contacts and "c.s.good" in fake.contacts


async def test_tags_are_imported_with_imported_source():
    ctx, fake, _ = make_env()
    await run(ctx, b"- fqn: c.s.a\n  tags:\n    sensitivity: pii\n", "yaml")
    assert fake.tags[("c.s.a", "sensitivity")] == {"value": "pii", "source": "imported"}


async def test_round_trip_is_identical():
    ctx, fake, _ = make_env()
    fake.contacts["iceberg"] = {
        "fqn": "iceberg",
        "owner": "root",
        "team": None,
        "oncall": None,
        "support_channel": "#data",
        "source": "imported",
    }
    fake.contacts["iceberg.demo.t"] = {
        "fqn": "iceberg.demo.t",
        "owner": "bob",
        "team": "data-eng",
        "oncall": None,
        "support_channel": None,
        "source": "manual",
    }
    fake.tags[("iceberg.demo.t", "sensitivity")] = {"value": "pii", "source": "manual"}
    fake.tags[("iceberg.demo.t", "domain")] = {"value": "sales", "source": "imported"}

    original = await export_rows(ctx)
    text = to_yaml(original).encode()

    # Re-importing the export into the same state changes nothing and writes nothing.
    writes_before = len(fake.writes)
    report = await run(ctx, text, "yaml")
    assert (report["created"], report["updated"], report["skipped"]) == (0, 0, len(original))
    assert len(fake.writes) == writes_before

    # Importing into an empty store reproduces the same export.
    empty_ctx, empty_fake, _ = make_env()
    report = await run(empty_ctx, text, "yaml")
    assert report["errors"] == [] and report["created"] == len(original)
    assert await export_rows(empty_ctx) == original
    csv_rows = await export_rows(empty_ctx)
    assert "fqn,owner,team,oncall,support_channel,tag.domain,tag.sensitivity" in to_csv(csv_rows).splitlines()[0]


# ---------------------------------------------------------------- HTTP layer


def make_app(ctx):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/gov_metadata_import")
    app.state.ctx = ctx
    return app


async def test_http_import_dry_run_and_admin_guard():
    ctx, fake, _ = make_env()
    app = make_app(ctx)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        files = {"file": ("tags.yaml", b"- fqn: c.s.a\n  owner: x\n", "text/yaml")}
        r = await c.post(
            "/api/v1/gov_metadata_import/import",
            params={"dry_run": "true"},
            files=files,
            headers={"X-Console-User": "alice"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["created"] == 1 and fake.writes == []

        r = await c.post(
            "/api/v1/gov_metadata_import/import",
            params={"overwrite": "true"},
            files=files,
            headers={"X-Console-User": "alice"},
        )
        assert r.status_code == 403

        r = await c.post(
            "/api/v1/gov_metadata_import/import",
            files={"file": ("t.json", b"[]", "text/plain")},
            headers={"X-Console-User": "alice"},
        )
        assert r.status_code == 422

        r = await c.post("/api/v1/gov_metadata_import/import", files=files, headers={"X-Console-User": "alice"})
        assert r.status_code == 200 and fake.contacts["c.s.a"]["owner"] == "x"

        r = await c.get("/api/v1/gov_metadata_import/export", params={"format": "yaml"})
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/yaml")
        assert yaml.safe_load(r.text) == [{"fqn": "c.s.a", "owner": "x", "tags": {}}]

        r = await c.get("/api/v1/gov_metadata_import/export", params={"format": "csv"})
        assert r.headers["content-type"].startswith("text/csv")
        assert r.text.splitlines()[0] == "fqn,owner,team,oncall,support_channel"

        r = await c.get("/api/v1/gov_metadata_import/export", params={"format": "xml"})
        assert r.status_code == 422


async def test_http_import_without_gov_tags_is_503():
    ctx = make_ctx(db=FakeDb())  # gov_tags never registered
    app = make_app(ctx)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/v1/gov_metadata_import/import", files={"file": ("t.yaml", b"[]", "text/yaml")})
        assert r.status_code == 503


# ---------------------------------------------------------------- bundle provider


async def test_bundle_export_plan_apply_round_trip():
    ctx, fake, _ = make_env()
    fake.contacts["c.s.a"] = {
        "fqn": "c.s.a",
        "owner": "alice",
        "team": None,
        "oncall": None,
        "support_channel": None,
        "source": "manual",
    }
    fake.tags[("c.s.a", "sensitivity")] = {"value": "pii", "source": "manual"}
    provider = GovTagsExportProvider()
    assert (provider.id, provider.order) == ("gov_tags_export", 70)

    files = await provider.export(ctx, None)
    assert [f.path for f in files] == [BUNDLE_PATH]
    assert files[0].content == dump_json([{"fqn": "c.s.a", "owner": "alice", "tags": {"sensitivity": "pii"}}])

    items = await provider.plan(ctx, {BUNDLE_PATH: files[0].content})
    assert [i.action for i in items] == ["noop"]

    # Target environment is empty: the bundle creates the object.
    target_ctx, target_fake, _ = make_env()
    items = await provider.plan(target_ctx, {BUNDLE_PATH: files[0].content})
    assert [i.action for i in items] == ["create"]
    result = await provider.apply(target_ctx, items[0])
    assert result.status == "ok"
    assert target_fake.contacts["c.s.a"]["owner"] == "alice"
    assert target_fake.tags[("c.s.a", "sensitivity")]["value"] == "pii"

    # A manual value on the target is kept and reported as a warning.
    target_fake.contacts["c.s.a"]["owner"] = "carol"
    target_fake.contacts["c.s.a"]["source"] = "manual"
    items = await provider.plan(target_ctx, {BUNDLE_PATH: files[0].content})
    assert items[0].action == "noop" and items[0].warnings == ["manual value kept: owner"]


async def test_bundle_export_selection_filters_fqns():
    ctx, fake, _ = make_env()
    fake.contacts["c.s.a"] = {
        "fqn": "c.s.a",
        "owner": "a",
        "team": None,
        "oncall": None,
        "support_channel": None,
        "source": "imported",
    }
    fake.contacts["c.s.b"] = {
        "fqn": "c.s.b",
        "owner": "b",
        "team": None,
        "oncall": None,
        "support_channel": None,
        "source": "imported",
    }
    files = await GovTagsExportProvider().export(ctx, {"fqns": ["C.S.B"]})
    assert [r["fqn"] for r in yaml.safe_load(files[0].content)] == ["c.s.b"]


async def test_bundle_plan_reports_bad_rows_as_blocked():
    ctx = make_env()[0]
    items = await GovTagsExportProvider().plan(ctx, {BUNDLE_PATH: b'[{"fqn": "a..b"}]'})
    assert items[0].action == "blocked" and "invalid fqn" in items[0].warnings[0]


async def test_feature_loads_after_gov_tags_and_registers_bundle_provider():
    from console_api.testing import app_client

    async with app_client(["gov_tags", "gov_metadata_import"], db=FakeDb(), run_migrations=False) as c:
        status = {f["id"]: f["status"] for f in (await c.get("/api/v1/features")).json()}
        assert status["gov_metadata_import"] == "ok", status
        assert c.ctx.registry.get("bundle_provider", "gov_tags_export") is not None
        assert (await c.get("/api/v1/gov_metadata_import/export")).status_code == 200


def test_csv_rejects_bare_tags_column():
    with pytest.raises(ParseError, match="tag.<key>"):
        parse_document("csv", b"fqn,owner,tags\nc.s.a,alice,domain=sales;tier=gold\n")
