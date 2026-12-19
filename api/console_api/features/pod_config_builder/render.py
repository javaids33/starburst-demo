"""Pure rendering of pod tenant configs: Starkey sidecar YAML, docker compose and Helm values. No I/O.

Two targets: "starkey" (default) is the real sidecar (sidecar/src/starkey/config.py): it reads only
STARKEY_* environment variables, and the Helm chart maps config.<key> to STARKEY_<KEY>. Output keys are
Settings field names, with read-only / read-write presets taken from sidecar/deploy/examples. "demo" is the
example duck-sidecar (SIDECAR_CONFIG + tenant YAML) and is only for the sidecar/examples/iceberg-sidecar image.

The demo YAML keys follow sidecar/examples/iceberg-sidecar/config/team-alpha.yaml exactly:
tenant, catalog.uri, s3.{endpoint,region,use_ssl,url_style}, refresh_interval_seconds,
tables[{namespace, table, as, filter?}], plus console.api_url. `columns` is emitted only when
the user selected a subset (team-alpha has no such key).

Environment (feature-local, read at call time):
  CONSOLE_POD_MEMORY_BUDGET  per-pod memory budget, default 2GB (bytes or 512MB / 2GB style)
  CONSOLE_POD_IMAGE          Starkey sidecar image, default starkey:local
  CONSOLE_API_URL            console.api_url written into the config, default http://api:8700
  CONSOLE_POD_S3_REGION      s3.region, default us-east-1
Credentials are never rendered: compose and Helm output reference host env / secrets by name only.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import yaml

from console_api.core.settings import Settings

log = logging.getLogger("console.pod_config_builder")

DEFAULT_BUDGET = "2GB"
DEFAULT_IMAGE = "starkey:local"
DEFAULT_API_URL = "http://api:8700"
DEFAULT_REGION = "us-east-1"
CONFIG_FILE_TEMPLATE = "{tenant}.yaml"

_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGT]?)I?B?\s*$", re.IGNORECASE)
_UNIT = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}


def parse_size(text: str) -> int:
    """'2GB' -> 2147483648, '512mb' -> 536870912, '1024' -> 1024. Raises ValueError."""
    m = _SIZE_RE.match(text or "")
    if not m:
        raise ValueError(f"invalid size {text!r}; expected e.g. 2GB or 1073741824")
    return int(float(m.group(1)) * _UNIT[m.group(2).upper()])


def memory_budget_bytes() -> int:
    raw = os.environ.get("CONSOLE_POD_MEMORY_BUDGET") or DEFAULT_BUDGET
    try:
        return parse_size(raw)
    except ValueError:
        log.warning("CONSOLE_POD_MEMORY_BUDGET=%r is invalid; using %s", raw, DEFAULT_BUDGET)
        return parse_size(DEFAULT_BUDGET)


def format_bytes(n: int | float) -> str:
    for unit, div in (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if n >= div:
            return f"{n / div:.1f} {unit}"
    return f"{int(n)} B"


@dataclass(frozen=True)
class TableSpec:
    """A validated table entry: lowercase identifiers, columns and filter already checked."""

    schema: str
    table: str
    alias: str
    columns: tuple[str, ...] | None = None
    filter: str | None = None


READ_ONLY_PRESET: dict[str, Any] = {
    "starburst_enabled": False,
    "hms_enabled": False,
    "iceberg_enabled": False,
    "duckdb_mode": "memory",
}


@dataclass(frozen=True)
class StarkeyOptions:
    """Validated inputs for the real sidecar's settings."""

    mode: str = "read-only"  # read-only | read-write
    environment: str = "dev"  # STARKEY_MODE: dev | staging | prod
    owned_namespaces: tuple[str, ...] = ()
    s3_buckets: tuple[str, ...] = ()
    starburst_host: str = ""
    starburst_port: int | None = None
    compaction: bool = True
    snapshot_expiry: bool = True
    orphan_cleanup: bool = True
    manifest_rewrite: bool = True
    target_file_size_mb: int = 128
    snapshot_min_age_hours: int = 168


def starkey_config(tenant: str, tables: list[TableSpec], opts: StarkeyOptions, settings: Settings) -> dict[str, Any]:
    """Settings-field -> value for the real Starkey sidecar (keys are sidecar Settings field names)."""
    raw = settings.s3_endpoint
    cfg: dict[str, Any] = {
        "mode": opts.environment,
        "tenant_id": tenant,
        "owned_namespaces": ",".join(opts.owned_namespaces),
        "s3_buckets": ",".join(opts.s3_buckets),
        "s3_region": os.environ.get("CONSOLE_POD_S3_REGION") or DEFAULT_REGION,
        "s3_endpoint_url": raw,
        "s3_path_style": True,
    }
    policies = []
    for t in tables:
        item: dict[str, Any] = {"schema": t.schema, "table": t.table}
        if t.alias != t.table:
            item["alias"] = t.alias
        if t.columns:
            item["select"] = ", ".join(t.columns)
        if t.filter:
            item["filter"] = t.filter
        policies.append(item)
    cfg["policy_tables"] = json.dumps(policies, separators=(",", ":"))
    if opts.mode == "read-write":
        warehouse = f"s3://{opts.s3_buckets[0]}/iceberg"
        host = opts.starburst_host or settings.trino_host
        cfg.update(
            starburst_enabled=True,
            starburst_host=host,
            starburst_port=opts.starburst_port or (settings.trino_port if not opts.starburst_host else 8443),
            starburst_tls_enabled=opts.environment != "dev" or bool(opts.starburst_host),
            hms_enabled=False,
            iceberg_enabled=True,
            iceberg_catalog_type="rest",
            iceberg_catalog_uri=settings.iceberg_rest_uri,
            iceberg_warehouse=warehouse,
            iceberg_namespace=opts.owned_namespaces[0],
            iceberg_target_file_size_mb=opts.target_file_size_mb,
            iceberg_compaction_enabled=opts.compaction,
            iceberg_snapshot_expiry_enabled=opts.snapshot_expiry,
            iceberg_snapshot_min_age_hours=opts.snapshot_min_age_hours,
            iceberg_orphan_cleanup_enabled=opts.orphan_cleanup,
            iceberg_manifest_rewrite_enabled=opts.manifest_rewrite,
            duckdb_mode="memory",
        )
    else:
        cfg.update(READ_ONLY_PRESET)
    cfg["console_url"] = os.environ.get("CONSOLE_API_URL") or DEFAULT_API_URL
    return cfg


def _env_value(v: Any) -> str:
    return str(v).lower() if isinstance(v, bool) else str(v)


def render_starkey(fmt: str, tenant: str, cfg: dict[str, Any], budget: int) -> str:
    """yaml = Helm-values file in the shape of sidecar/deploy/examples; compose = env block; helm = values.yaml."""
    image = os.environ.get("CONSOLE_POD_IMAGE") or DEFAULT_IMAGE
    if fmt == "yaml":
        return dump_yaml({"config": cfg})
    if fmt == "compose":
        env = {f"STARKEY_{k.upper()}": _env_value(v) for k, v in cfg.items()}
        env["AWS_ACCESS_KEY_ID"] = "${AWS_ACCESS_KEY_ID}"
        env["AWS_SECRET_ACCESS_KEY"] = "${AWS_SECRET_ACCESS_KEY}"
        doc = {
            "services": {
                f"{tenant}-sidecar": {
                    "image": image,
                    "command": ["python", "-m", "starkey.main"],
                    "environment": env,
                    "deploy": {"resources": {"limits": {"memory": _compose_mem(budget)}}},
                }
            }
        }
        return dump_yaml(doc)
    if fmt == "helm":
        repo, tag = _split_image(image)
        mem = _helm_mem(budget)
        values = {
            "image": {"repository": repo, "tag": tag, "pullPolicy": "IfNotPresent"},
            "resources": {"requests": {"memory": mem}, "limits": {"memory": mem}},
            "config": cfg,
        }
        return dump_yaml(values)
    raise ValueError(f"unknown format {fmt!r}")


def sidecar_config(tenant: str, tables: list[TableSpec], refresh_seconds: int, settings: Settings) -> dict[str, Any]:
    """The per-tenant sidecar config as a plain dict (key order = team-alpha.yaml order)."""
    raw = settings.s3_endpoint
    if "://" in raw:
        parts = urlsplit(raw)
        endpoint, use_ssl = parts.netloc, parts.scheme == "https"
    else:
        endpoint, use_ssl = raw, False
    entries: list[dict[str, Any]] = []
    for t in tables:
        entry: dict[str, Any] = {"namespace": t.schema, "table": t.table, "as": t.alias}
        if t.columns:
            entry["columns"] = list(t.columns)
        if t.filter:
            entry["filter"] = t.filter
        entries.append(entry)
    return {
        "tenant": tenant,
        "catalog": {"uri": settings.iceberg_rest_uri},
        "s3": {
            "endpoint": endpoint,
            "region": os.environ.get("CONSOLE_POD_S3_REGION") or DEFAULT_REGION,
            "use_ssl": use_ssl,
            "url_style": "path",
        },
        "refresh_interval_seconds": refresh_seconds,
        "tables": entries,
        "console": {"api_url": os.environ.get("CONSOLE_API_URL") or DEFAULT_API_URL},
    }


class _Dumper(yaml.SafeDumper):
    """Multi-line strings as literal blocks so embedded YAML stays readable in compose/Helm output."""


def _str_representer(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_Dumper.add_representer(str, _str_representer)


def dump_yaml(obj: Any) -> str:
    return yaml.dump(obj, Dumper=_Dumper, sort_keys=False, default_flow_style=False, allow_unicode=True, width=100)


def _split_image(image: str) -> tuple[str, str]:
    repo, sep, tag = image.rpartition(":")
    if sep and "/" not in tag:
        return repo, tag
    return image, "latest"


def _compose_mem(b: int) -> str:
    return f"{b // 1024**3}g" if b % 1024**3 == 0 else f"{math.ceil(b / 1024**2)}m"


def _helm_mem(b: int) -> str:
    return f"{b // 1024**3}Gi" if b % 1024**3 == 0 else f"{math.ceil(b / 1024**2)}Mi"


def render(fmt: str, tenant: str, cfg: dict[str, Any], budget: int) -> str:
    """Render the sidecar config for the requested format. fmt: yaml | compose | helm."""
    config_yaml = dump_yaml(cfg)
    config_file = CONFIG_FILE_TEMPLATE.format(tenant=tenant)
    image = os.environ.get("CONSOLE_POD_IMAGE") or DEFAULT_IMAGE
    if fmt == "yaml":
        return config_yaml
    if fmt == "compose":
        doc = {
            "configs": {"sidecar-config": {"content": config_yaml}},
            "services": {
                f"{tenant}-sidecar": {
                    "image": image,
                    "environment": {
                        "SIDECAR_CONFIG": f"/config/{config_file}",
                        "STARKEY_CONSOLE_URL": cfg["console"]["api_url"],
                        # host/CI environment or a secret store supplies these; never written here
                        "AWS_ACCESS_KEY_ID": "${AWS_ACCESS_KEY_ID}",
                        "AWS_SECRET_ACCESS_KEY": "${AWS_SECRET_ACCESS_KEY}",
                    },
                    "configs": [{"source": "sidecar-config", "target": f"/config/{config_file}"}],
                    "deploy": {"resources": {"limits": {"memory": _compose_mem(budget)}}},
                }
            },
        }
        return dump_yaml(doc)
    if fmt == "helm":
        repo, tag = _split_image(image)
        values = {
            "tenant": tenant,
            "image": {"repository": repo, "tag": tag, "pullPolicy": "IfNotPresent"},
            "sidecar": {
                "env": {
                    "SIDECAR_CONFIG": f"/config/{config_file}",
                    "STARKEY_CONSOLE_URL": cfg["console"]["api_url"],
                },
                "config": {"fileName": config_file, "content": config_yaml},
            },
            "resources": {"limits": {"memory": _helm_mem(budget)}},
        }
        return dump_yaml(values)
    raise ValueError(f"unknown format {fmt!r}")


def budget_warnings(total_bytes: int, budget: int, has_filters: bool) -> list[str]:
    out: list[str] = []
    if total_bytes > budget:
        out.append(
            f"estimated pod data {format_bytes(total_bytes)} exceeds the pod memory budget "
            f"{format_bytes(budget)} (CONSOLE_POD_MEMORY_BUDGET); narrow the tables, columns or filters"
        )
    if has_filters:
        out.append("size estimate is the unfiltered table size; row filters are applied at load time and may reduce it")
    return out
