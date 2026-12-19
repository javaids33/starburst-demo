"""Fixture tests for SQL splitting and edge inference."""

from __future__ import annotations

import io
import zipfile

import pytest

from console_api.features.import_sql import parse as P

A = "CREATE TABLE iceberg.s.x AS SELECT id FROM iceberg.raw.events;"
B = "INSERT INTO iceberg.s.y SELECT * FROM iceberg.s.x;"


def edges(p: dict) -> set[tuple[str, str, str]]:
    return {(e["from"], e["to"], e["source"]) for e in p["edges"]}


def test_split_respects_quotes_and_comments() -> None:
    sql = "SELECT 'a;b' AS c; -- x; y\nSELECT 2 /* ; */; ;\n-- trailing"
    parts = P.split_statements(sql)
    assert parts[0] == "SELECT 'a;b' AS c"
    assert parts[1].endswith("SELECT 2 /* ; */")
    assert len(parts) == 3  # trailing comment-only fragment is kept raw, analysis drops it


def test_ctas_then_reader_infers_edge() -> None:
    p = P.build_proposal([{"path": "a.sql", "sql": A}, {"path": "b.sql", "sql": B}])
    assert edges(p) == {("a", "b", "inferred")}
    a = next(j for j in p["jobs"] if j["name"] == "a")
    assert a["writes"] == ["iceberg.s.x"] and a["reads"] == ["iceberg.raw.events"]
    assert p["edges"][0]["via"] == ["iceberg.s.x"]


def test_default_catalog_schema_qualify_names() -> None:
    files = [
        {"path": "a.sql", "sql": "CREATE TABLE x AS SELECT 1 AS id"},
        {"path": "b.sql", "sql": "SELECT * FROM Scratch.X"},
        {"path": "c.sql", "sql": "SELECT * FROM x"},
    ]
    p = P.build_proposal(files, "iceberg", "scratch")
    assert edges(p) == {("a", "b", "inferred"), ("a", "c", "inferred")}


def test_cte_names_are_not_reads_and_merge_target_is_write() -> None:
    sql = "WITH t AS (SELECT 1 AS id) SELECT * FROM t"
    assert P.analyze_statement(sql, "c", "s").reads == []
    m = P.analyze_statement(
        "MERGE INTO c.s.tgt t USING c.s.src s ON t.id = s.id WHEN MATCHED THEN DELETE", "c", "s")
    assert m.writes == ["c.s.tgt"] and m.reads == ["c.s.src"]


def test_header_edge_and_cycle_warning() -> None:
    files = [
        {"path": "etl/load.sql", "sql": "-- depends_on: etl/seed.sql\nINSERT INTO c.s.t SELECT 1"},
        {"path": "etl/seed.sql", "sql": "SELECT 1"},
    ]
    p = P.build_proposal(files)
    assert edges(p) == {("etl_seed", "etl_load", "header")}
    cyc = P.build_proposal([
        {"path": "a.sql", "sql": "CREATE TABLE c.s.a AS SELECT * FROM c.s.b"},
        {"path": "b.sql", "sql": "CREATE TABLE c.s.b AS SELECT * FROM c.s.a"},
    ])
    assert len(cyc["edges"]) == 1
    assert any("cycle" in w for w in cyc["warnings"])


def test_header_beats_inferred_in_cycle() -> None:
    files = [
        {"path": "a.sql", "sql": "-- depends_on: b.sql\nCREATE TABLE c.s.a AS SELECT 1"},
        {"path": "b.sql", "sql": "CREATE TABLE c.s.b AS SELECT * FROM c.s.a"},
    ]
    p = P.build_proposal(files)
    assert edges(p) == {("b", "a", "header")}
    assert any("cycle" in w for w in p["warnings"])


def test_unknown_header_and_unparseable_statement() -> None:
    p = P.build_proposal([{"path": "a.sql", "sql": "-- depends_on: nope.sql\nSELECT FROM WHERE ;;; (("}])
    assert any("nope.sql" in w for w in p["warnings"])
    assert any("verbatim" in w for w in p["warnings"])
    assert p["jobs"][0]["statements"]


def test_empty_file_skipped_and_duplicate_names_deduped() -> None:
    p = P.build_proposal([
        {"path": "a-b.sql", "sql": "SELECT 1"}, {"path": "a_b.sql", "sql": "SELECT 2"},
        {"path": "e.sql", "sql": "-- nothing"},
    ])
    assert sorted(j["name"] for j in p["jobs"]) == ["a_b", "a_b_2"]
    assert any("e.sql" in w for w in p["warnings"])


def test_zip_extraction_and_safety() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("sql/a.sql", A)
        z.writestr("sql/readme.md", "x")
        z.writestr("../evil.sql", "SELECT 1")
        z.writestr("__MACOSX/a.sql", "junk")
    files, warnings = P.files_from_zip(buf.getvalue())
    assert [f["path"] for f in files] == ["sql/a.sql"]
    assert any("unsafe" in w for w in warnings)
    with pytest.raises(P.ImportError_):
        P.files_from_zip(b"not a zip")


def test_clean_files_validation() -> None:
    with pytest.raises(P.ImportError_):
        P.clean_files([{"path": "/abs.sql", "sql": "x"}])
    with pytest.raises(P.ImportError_):
        P.clean_files([])
    with pytest.raises(P.ImportError_):
        P.clean_files([{"path": "a.sql", "sql": "x"}, {"path": "a.sql", "sql": "y"}])
