"""Connector templates served by GET /connectors, and secret-key detection."""

from __future__ import annotations

import re
from typing import Any

SECRET_KEY_RE = re.compile(r"password|secret|token|key", re.I)
PROP_KEY_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
READ_ONLY = frozenset({"system", "jmx"})
REDACTED = "****"


def is_secret_key(key: str) -> bool:
    return bool(SECRET_KEY_RE.search(key))


def _f(key: str, label: str, type_: str = "string", *, required: bool = False, default: Any = None,
       secret: bool | None = None) -> dict[str, Any]:
    return {"key": key, "label": label, "type": type_, "secret": is_secret_key(key) if secret is None else secret,
            "required": required, "default": default}


def _jdbc(url_hint: str) -> list[dict[str, Any]]:
    return [
        _f("connection-url", f"JDBC URL ({url_hint})", required=True),
        _f("connection-user", "User"),
        _f("connection-password", "Password"),
    ]


# connector name -> (trino connector id, fields)
TEMPLATES: dict[str, tuple[str, list[dict[str, Any]]]] = {
    "postgresql": ("postgresql", _jdbc("jdbc:postgresql://host:5432/db")),
    "mysql": ("mysql", _jdbc("jdbc:mysql://host:3306")),
    "mariadb": ("mariadb", _jdbc("jdbc:mariadb://host:3306")),
    "sqlserver": ("sqlserver", _jdbc("jdbc:sqlserver://host:1433;databaseName=db")),
    "oracle": ("oracle", _jdbc("jdbc:oracle:thin:@host:1521/service")),
    "clickhouse": ("clickhouse", _jdbc("jdbc:clickhouse://host:8123/")),
    "snowflake": ("snowflake", _jdbc("jdbc:snowflake://acct.snowflakecomputing.com")),
    "iceberg": ("iceberg", [
        _f("iceberg.catalog.type", "Catalog type", required=True, default="rest"),
        _f("iceberg.rest-catalog.uri", "REST catalog URI", required=True, default="http://iceberg-rest:8181"),
        _f("iceberg.rest-catalog.warehouse", "Warehouse"),
        _f("iceberg.rest-catalog.security", "REST security (NONE|OAUTH2)", default="NONE"),
        _f("iceberg.rest-catalog.oauth2.token", "OAuth2 token"),
    ]),
    "delta_lake": ("delta_lake", [
        _f("hive.metastore.uri", "Metastore URI", required=True, default="thrift://metastore:9083"),
        _f("delta.register-table-procedure.enabled", "Enable register_table", "boolean", default=False),
    ]),
    "hive": ("hive", [
        _f("hive.metastore.uri", "Metastore URI", required=True, default="thrift://metastore:9083"),
        _f("fs.native-s3.enabled", "Native S3", "boolean", default=False),
    ]),
    "tpch": ("tpch", [_f("tpch.splits-per-node", "Splits per node", "integer", default=4)]),
    "tpcds": ("tpcds", [_f("tpcds.splits-per-node", "Splits per node", "integer", default=4)]),
    "memory": ("memory", [_f("memory.max-data-per-node", "Max data per node", default="128MB")]),
    "faker": ("faker", [_f("faker.null-probability", "Null probability", "number", default=0.5)]),
    "duckdb": ("duckdb", [_f("connection-url", "DuckDB URL", required=True, default="jdbc:duckdb:/tmp/duck.db")]),
    "mongodb": ("mongodb", [
        _f("mongodb.connection-url", "Connection URL", required=True, secret=True),
    ]),
    "kafka": ("kafka", [
        _f("kafka.nodes", "Bootstrap nodes", required=True, default="kafka:9092"),
        _f("kafka.table-names", "Table names"),
        _f("kafka.default-schema", "Default schema", default="default"),
    ]),
    "elasticsearch": ("elasticsearch", [
        _f("elasticsearch.host", "Host", required=True),
        _f("elasticsearch.port", "Port", "integer", default=9200),
        _f("elasticsearch.default-schema-name", "Default schema", default="default"),
        _f("elasticsearch.auth.user", "User"),
        _f("elasticsearch.auth.password", "Password"),
    ]),
    "bigquery": ("bigquery", [
        _f("bigquery.project-id", "Project ID", required=True),
        _f("bigquery.credentials-key", "Credentials key (base64)", required=True),
    ]),
    "prometheus": ("prometheus", [
        _f("prometheus.uri", "URI", required=True, default="http://prometheus:9090"),
    ]),
}


def connector_id(connector: str) -> str:
    return TEMPLATES[connector][0] if connector in TEMPLATES else connector


def templates() -> list[dict[str, Any]]:
    return [{"id": k, "connector": v[0], "label": k, "fields": v[1]} for k, v in TEMPLATES.items()]
