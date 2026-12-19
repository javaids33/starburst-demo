"""Policy expression validation (sqlglot, trino dialect). Pure functions, no I/O.

Allowed: comparisons, AND/OR/NOT, IN (literal lists), BETWEEN, IS [NOT] NULL, literals, bare column references and
the allowlisted functions. Everything else (subqueries, DDL, other functions, qualified columns, ...) is rejected.
"""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.dialects.trino import Trino
from sqlglot.errors import SqlglotError

ALLOWED_FUNCTIONS = frozenset(
    {"sha256", "to_hex", "to_utf8", "regexp_replace", "substr", "concat", "lower", "upper", "coalesce"}
)
MAX_EXPR_CHARS = 2000
IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,127}$")

_ALLOWED_NODES: tuple[type[exp.Expression], ...] = (
    exp.Column, exp.Identifier, exp.Literal, exp.Null, exp.Boolean, exp.Paren, exp.Tuple, exp.Neg,
    exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.And, exp.Or, exp.Not, exp.In, exp.Between, exp.Is,
    # functions (names are re-checked against ALLOWED_FUNCTIONS from the token stream)
    exp.SHA2Digest, exp.Encode, exp.Hex, exp.RegexpReplace, exp.Substring, exp.Concat, exp.Lower, exp.Upper,
    exp.Coalesce, exp.Anonymous,
)


class PolicyError(ValueError):
    """A policy expression is not allowed (maps to HTTP 422)."""


def check_ident(name: str, what: str = "identifier") -> str:
    if not isinstance(name, str) or not IDENT_RE.match(name):
        raise PolicyError(f"invalid {what}: {name!r} (lowercase letters, digits and underscore only)")
    return name


def validate_expression(sql: str) -> str:
    """Return the normalized (trino, quoted-identifier) form of a policy expression or raise PolicyError."""
    if not isinstance(sql, str) or not sql.strip():
        raise PolicyError("expression must not be empty")
    if len(sql) > MAX_EXPR_CHARS:
        raise PolicyError(f"expression longer than {MAX_EXPR_CHARS} characters")
    try:
        trees = sqlglot.parse(sql, read="trino")
        tokens = Trino().tokenize(sql)
    except SqlglotError as e:
        raise PolicyError(f"cannot parse expression: {str(e).splitlines()[0]}") from e
    if len(trees) != 1 or trees[0] is None:
        raise PolicyError("expression must be a single SQL expression")
    tree = trees[0]
    # function names straight from the token stream: a name followed by '(' that is not allowlisted is rejected,
    # whatever sqlglot normalizes it to (e.g. sha512 -> SHA2Digest)
    for i, tok in enumerate(tokens[:-1]):
        if tokens[i + 1].token_type.name == "L_PAREN" and tok.token_type.name == "VAR":
            if tok.text.lower() not in ALLOWED_FUNCTIONS:
                raise PolicyError(f"function not allowed: {tok.text}")
    for node in tree.walk():
        if not isinstance(node, _ALLOWED_NODES):
            shown = node.sql(dialect="trino")[:60]
            raise PolicyError(f"not allowed in a policy expression: {type(node).__name__} ({shown})")
        if isinstance(node, exp.Anonymous) and str(node.name).lower() not in ALLOWED_FUNCTIONS:
            raise PolicyError(f"function not allowed: {node.name}")
        if isinstance(node, exp.Column):
            if node.table or node.args.get("db") or node.args.get("catalog"):
                raise PolicyError(f"qualified column not allowed: {node.sql(dialect='trino')}")
            ident = node.this
            if not isinstance(ident, exp.Identifier) or not IDENT_RE.match(str(ident.this).lower()):
                raise PolicyError(f"invalid column name: {node.name!r}")
            ident.set("this", str(ident.this).lower())  # Trino identifiers are case-insensitive; store lowercase
        if isinstance(node, exp.In) and (node.args.get("query") or node.args.get("unnest")):
            raise PolicyError("IN (subquery) is not allowed")
    return tree.sql(dialect="trino", identify=True)
