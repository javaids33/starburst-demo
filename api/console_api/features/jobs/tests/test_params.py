from __future__ import annotations

import pytest

from console_api.features.jobs import params as P
from console_api.features.jobs.outputs import write_targets


def test_literal_and_identifier_substitution() -> None:
    declared = {"t": {"type": "identifier", "default": "orders"}, "who": "o'brien", "n": {"type": "literal"}}
    vals = P.resolve(declared, {"n": 5})
    sql = P.substitute("INSERT INTO ${t} SELECT * FROM x WHERE a = ${who} AND n > ${n}", declared, vals)
    assert sql == "INSERT INTO orders SELECT * FROM x WHERE a = 'o''brien' AND n > 5"


def test_identifier_injection_rejected() -> None:
    declared = {"t": {"type": "identifier", "default": "a"}}
    with pytest.raises(P.ParamError):
        P.resolve(declared, {"t": "a; DROP TABLE x"})
    with pytest.raises(P.ParamError):
        P.resolve(declared, {"t": 'a"b'})


def test_unknown_and_missing_params() -> None:
    with pytest.raises(P.ParamError):
        P.resolve({"a": {"type": "literal"}}, {})  # required, no default
    with pytest.raises(P.ParamError):
        P.resolve({"a": 1}, {"zzz": 1})
    with pytest.raises(P.ParamError):
        P.validate_declarations([{"kind": "sql", "sql": "select ${nope}"}], {})


def test_dotted_identifier_ok() -> None:
    d = {"t": {"type": "identifier", "default": "iceberg.demo.orders"}}
    assert P.substitute("select * from ${t}", d, P.resolve(d, {})) == "select * from iceberg.demo.orders"


def test_write_targets() -> None:
    assert write_targets("CREATE TABLE t AS SELECT 1", "iceberg", "s") == ["iceberg.s.t"]
    assert write_targets("INSERT INTO C.S2.T (a) SELECT 1", "iceberg", "s") == ["c.s2.t"]
    assert write_targets("DELETE FROM s3.t WHERE a = 1", "iceberg", "s") == ["iceberg.s3.t"]
    assert write_targets("SELECT * FROM t", "iceberg", "s") == []
    assert write_targets("SET SESSION query_max_run_time = '5m'") == []
    assert write_targets("CREATE OR REPLACE VIEW v AS SELECT 1", "iceberg", "s") == ["iceberg.s.v"]
