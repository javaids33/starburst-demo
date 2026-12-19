import pytest

from console_api.features.pod_policy_compiler.validate import PolicyError, validate_expression


@pytest.mark.parametrize(
    "expr",
    [
        "region = 'eu'",
        "region IN ('eu','us') AND NOT archived",
        "amount BETWEEN 1 AND 10 OR note IS NULL",
        "note IS NOT NULL AND age >= 18 AND age <> 99",
        "to_hex(sha256(to_utf8(email)))",
        "regexp_replace(phone, '[0-9]', 'x')",
        "concat(substr(name, 1, 1), '***')",
        "coalesce(lower(a), upper(b), 'z')",
    ],
)
def test_allowed(expr):
    assert validate_expression(expr)


@pytest.mark.parametrize(
    "expr",
    [
        "id IN (SELECT id FROM iceberg.s.other)",
        "EXISTS (SELECT 1)",
        "(SELECT max(x) FROM t) > 1",
        "sha512(to_utf8(email))",
        "md5(to_utf8(email))",
        "random() < 0.5",
        "a = 1; DROP TABLE t",
        "DROP TABLE t",
        "t.region = 'eu'",
        "name LIKE 'a%'",
        "CAST(a AS varchar) = 'x'",
        "a || b = 'x'",
        "",
        "region = ",
    ],
)
def test_rejected(expr):
    with pytest.raises(PolicyError):
        validate_expression(expr)


def test_normalization_is_stable():
    assert validate_expression("Region  =  'eu'") == validate_expression("region = 'eu'")
