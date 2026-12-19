"""Kafka Connect REST: one Debezium Postgres connector per job (or reuse of one that already feeds the topic).

Per-job resources are named from the job id so jobs never share a replication slot:
connector `console-cdc-<id>-<created epoch>`, slot and publication `console_cdc_<id>_<created epoch>`.
The source password comes from CONSOLE_CDC_SOURCE_PASSWORD and is never stored in Postgres or returned by the API.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx

from ...core.sqlsafe import split_fqn
from .config import CdcConfig

log = logging.getLogger("console.repl_cdc")

HTTP_TIMEOUT_S = 10.0
SECRET_KEY_RE = re.compile(r"password|secret|token|credential", re.I)

# tests replace this to inject an httpx.MockTransport
client_factory: Callable[[], httpx.AsyncClient] = lambda: httpx.AsyncClient(timeout=HTTP_TIMEOUT_S)  # noqa: E731


class ConnectError(Exception):
    pass


def _suffix(job: dict[str, Any]) -> str:
    """Job id plus its creation second: a Trino Console DB reset reuses ids, and Kafka Connect keeps source offsets per
    connector name, so a recycled name would resume the old connector's position and skip the snapshot."""
    created = job.get("created_at")
    return f"{int(job['id'])}_{int(created.timestamp())}" if isinstance(created, datetime) else str(int(job["id"]))


def connector_name(job: dict[str, Any]) -> str:
    return "console-cdc-" + _suffix(job).replace("_", "-")


def slot_name(job: dict[str, Any]) -> str:
    return f"console_cdc_{_suffix(job)}"


def source_table_parts(job: dict[str, Any]) -> tuple[str, str]:
    """(schema, table) of the source table in the source database, from the Trino fqn catalog.schema.table."""
    st = job.get("source_table")
    if not st:
        raise ConnectError("source_table is required to register a Debezium connector")
    parts = split_fqn(st)
    if len(parts) != 3:
        raise ConnectError(f"source_table must be catalog.schema.table: {st!r}")
    return parts[1], parts[2]


def build_config(job: dict[str, Any], cfg: CdcConfig) -> dict[str, Any]:
    """Debezium Postgres connector config for a job (secrets included: send to Connect only, never log)."""
    schema, table = source_table_parts(job)
    topic = job["topic"]
    suffix = f".{schema}.{table}"
    conf: dict[str, Any] = {
        "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
        "plugin.name": "pgoutput",
        "database.hostname": cfg.source_host,
        "database.port": str(cfg.source_port),
        "database.user": cfg.source_user,
        "database.dbname": cfg.source_db,
        "schema.include.list": schema,
        "table.include.list": f"{schema}.{table}",
        "slot.name": slot_name(job),
        "publication.name": slot_name(job),
        "publication.autocreate.mode": "filtered",
        "snapshot.mode": "initial",
        "tombstones.on.delete": "false",
        "key.converter": "org.apache.kafka.connect.json.JsonConverter",
        "value.converter": "org.apache.kafka.connect.json.JsonConverter",
        "key.converter.schemas.enable": "false",
        "value.converter.schemas.enable": "false",
        "time.precision.mode": "connect",
        "decimal.handling.mode": "string",
        "binary.handling.mode": "base64",
    }
    if topic.endswith(suffix) and len(topic) > len(suffix):
        conf["topic.prefix"] = topic[: -len(suffix)]
    else:  # arbitrary topic name: route the table's default topic onto it
        prefix = slot_name(job)
        conf["topic.prefix"] = prefix
        conf["transforms"] = "route"
        conf["transforms.route.type"] = "org.apache.kafka.connect.transforms.RegexRouter"
        conf["transforms.route.regex"] = re.escape(f"{prefix}{suffix}")
        conf["transforms.route.replacement"] = topic
    for k, v in (job.get("connector_config") or {}).items():
        if not SECRET_KEY_RE.search(str(k)):
            conf[str(k)] = str(v)
    conf["database.password"] = cfg.source_password
    return conf


def produces_topic(conf: dict[str, Any], topic: str) -> bool:
    """Does an existing connector config already publish `topic` (default topic naming)?"""
    prefix = str(conf.get("topic.prefix") or "")
    tables = [t.strip() for t in str(conf.get("table.include.list") or "").split(",") if t.strip()]
    if conf.get("transforms"):
        repl = [v for k, v in conf.items() if k.endswith(".replacement")]
        if topic in repl:
            return True
    return any(f"{prefix}.{t}" == topic for t in tables)


async def _req(method: str, url: str, **kw: Any) -> httpx.Response:
    try:
        async with client_factory() as c:
            return await c.request(method, url, **kw)
    except httpx.HTTPError as e:
        raise ConnectError(f"Kafka Connect unreachable at {url.split('/connectors')[0]}: "
                           f"{type(e).__name__}") from e


async def list_connectors(cfg: CdcConfig) -> dict[str, dict[str, Any]]:
    r = await _req("GET", f"{cfg.connect_url}/connectors?expand=info")
    if r.status_code != 200:
        raise ConnectError(f"Kafka Connect GET /connectors: HTTP {r.status_code}")
    data = r.json()
    if isinstance(data, list):  # old Connect without expand
        return {n: {} for n in data}
    return {n: (v.get("info") or {}).get("config") or {} for n, v in data.items()}


async def status(cfg: CdcConfig, name: str) -> dict[str, Any]:
    r = await _req("GET", f"{cfg.connect_url}/connectors/{name}/status")
    if r.status_code == 404:
        return {"name": name, "state": "MISSING"}
    if r.status_code != 200:
        raise ConnectError(f"Kafka Connect status {name}: HTTP {r.status_code}")
    d = r.json()
    tasks = d.get("tasks") or []
    out = {"name": name, "state": (d.get("connector") or {}).get("state"),
           "tasks": [{"id": t.get("id"), "state": t.get("state")} for t in tasks]}
    failed = [t for t in tasks if t.get("state") == "FAILED"]
    if failed:
        out["error"] = str(failed[0].get("trace") or "")[:500]
    return out


async def ensure(job: dict[str, Any], cfg: CdcConfig) -> tuple[str, str]:
    """Return (connector name, action) where action is existing|reused|created."""
    existing = await list_connectors(cfg)
    if job.get("connector_name") and job["connector_name"] in existing:
        return job["connector_name"], "existing"
    for name, conf in sorted(existing.items()):
        if conf and produces_topic(conf, job["topic"]):
            return name, "reused"
    name = connector_name(job)
    r = await _req("PUT", f"{cfg.connect_url}/connectors/{name}/config", json=build_config(job, cfg))
    if r.status_code not in (200, 201):
        msg = ""
        with contextlib.suppress(Exception):
            msg = str(r.json().get("message") or "")
        raise ConnectError(f"Kafka Connect rejected connector {name}: HTTP {r.status_code} {msg}".strip())
    return name, "created"


async def delete(cfg: CdcConfig, name: str) -> bool:
    r = await _req("DELETE", f"{cfg.connect_url}/connectors/{name}")
    return r.status_code in (200, 204)


async def drop_slot(cfg: CdcConfig, slot: str, attempts: int = 10, wait_s: float = 1.0) -> bool:
    """Drop the job's replication slot and publication in the source DB (an orphan slot pins WAL forever).

    The slot stays active for a moment after the connector is deleted, so retry while it is in use.
    """
    import psycopg

    if not re.match(r"^[a-z0-9_]+$", slot):
        raise ValueError(f"invalid slot name {slot!r}")
    conninfo = psycopg.conninfo.make_conninfo(
        host=cfg.source_host, port=cfg.source_port, dbname=cfg.source_db, user=cfg.source_user,
        password=cfg.source_password, connect_timeout=5)
    for i in range(attempts):
        try:
            async with await psycopg.AsyncConnection.connect(conninfo, autocommit=True) as conn:
                cur = await conn.execute(
                    "SELECT active FROM pg_replication_slots WHERE slot_name = %s", (slot,))
                row = await cur.fetchone()
                if row and row[0]:
                    raise RuntimeError("slot still active")
                if row:
                    await conn.execute("SELECT pg_drop_replication_slot(%s)", (slot,))
                await conn.execute(f'DROP PUBLICATION IF EXISTS "{slot}"')
                return True
        except Exception as e:  # noqa: BLE001
            if i == attempts - 1:
                log.warning("repl_cdc: could not drop replication slot %s: %s", slot, e)
                return False
            await asyncio.sleep(wait_s)
    return False
