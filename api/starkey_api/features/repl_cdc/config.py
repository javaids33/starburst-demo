"""repl_cdc runtime configuration (environment variables; core Settings is shared and not extended).

| env var | default | meaning |
| --- | --- | --- |
| STARKEY_CDC_CONNECT_URL | http://connect:8083 | Kafka Connect REST (profile `cdc`) |
| STARKEY_CDC_KAFKA_NODES | redpanda:9092 | bootstrap servers as Trino sees them |
| STARKEY_CDC_KAFKA_CATALOG | repl_cdc | Trino kafka catalog managed through catalogs_admin |
| STARKEY_CDC_TOPIC_DESCRIPTION_DIR | /etc/trino/kafka-topics | repl_cdc_infra mount (optional for this feature) |
| STARKEY_CDC_SOURCE_HOST / _PORT / _DB / _USER | src-postgres / 5432 / shop / starkey | Debezium source DB |
| STARKEY_CDC_SOURCE_PASSWORD | starkey (local dev default) | never stored in Postgres, never returned |
| STARKEY_CDC_POLL_S | 10 | worker interval per job |
| STARKEY_CDC_MAX_BATCH | 100000 | max messages per partition per batch |
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env(name: str, default: str) -> str:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


@dataclass(frozen=True)
class CdcConfig:
    connect_url: str
    kafka_nodes: str
    kafka_catalog: str
    topic_description_dir: str
    source_host: str
    source_port: int
    source_db: str
    source_user: str
    source_password: str
    poll_s: float
    max_batch: int


def load() -> CdcConfig:
    return CdcConfig(
        connect_url=_env("STARKEY_CDC_CONNECT_URL", "http://connect:8083").rstrip("/"),
        kafka_nodes=_env("STARKEY_CDC_KAFKA_NODES", "redpanda:9092"),
        kafka_catalog=_env("STARKEY_CDC_KAFKA_CATALOG", "repl_cdc"),
        topic_description_dir=_env("STARKEY_CDC_TOPIC_DESCRIPTION_DIR", "/etc/trino/kafka-topics"),
        source_host=_env("STARKEY_CDC_SOURCE_HOST", "src-postgres"),
        source_port=int(_env("STARKEY_CDC_SOURCE_PORT", "5432")),
        source_db=_env("STARKEY_CDC_SOURCE_DB", "shop"),
        source_user=_env("STARKEY_CDC_SOURCE_USER", "starkey"),
        source_password=_env("STARKEY_CDC_SOURCE_PASSWORD", "starkey"),
        poll_s=float(_env("STARKEY_CDC_POLL_S", "10")),
        max_batch=int(_env("STARKEY_CDC_MAX_BATCH", "100000")),
    )
