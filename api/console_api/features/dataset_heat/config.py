"""Thresholds and cleanup policy (stored as one JSON row; every key is optional and falls back to DEFAULTS)."""

from __future__ import annotations

from typing import Any

DEFAULTS: dict[str, Any] = {
    # rating (see rating.rate): evaluated top to bottom, first match wins
    "hot_reads_7d": 25,  # hot: at least this many reads in the last 7 days
    "warm_reads_30d": 5,  # warm: at least this many reads in the last 30 days
    "cool_days": 30,  # cool: last read within this many days
    "cold_days": 90,  # cold: last read within this many days; older (or never read) is dormant
    # cleanup
    "idle_days": 60,  # default X for "no reads in X days"
    "write_grace_days": 7,  # a write newer than this blocks cleanup
    "consumer_lookback_days": 365,  # a registered consumer that read it within this window blocks cleanup
    "keep_tags": ["keep", "critical", "do_not_delete", "retain"],
    "keep_tier_values": ["critical", "tier0", "tier-0", "tier_0"],
    "pipeline_tools": ["dbt", "airflow", "dagster", "spark", "console"],
    "storage_usd_per_gb_month": 0.023,
    # inventory
    "exclude_catalogs": ["system", "jmx", "tpch", "tpcds", "memory", "postgres"],
    "federated_catalogs": ["src_pg", "src_mysql"],
    "lake_connectors": ["iceberg", "hive", "delta_lake", "hudi", "lakehouse"],
    "inventory_minutes": 30,
}

INT_KEYS = ("hot_reads_7d", "warm_reads_30d", "cool_days", "cold_days", "idle_days", "write_grace_days",
            "consumer_lookback_days", "inventory_minutes")
LIST_KEYS = ("keep_tags", "keep_tier_values", "pipeline_tools", "exclude_catalogs", "federated_catalogs",
             "lake_connectors")


class ConfigError(ValueError):
    pass


def merge(stored: dict[str, Any] | None) -> dict[str, Any]:
    cfg = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    for k, v in (stored or {}).items():
        if k in cfg and v is not None:
            cfg[k] = v
    return cfg


def validate(patch: dict[str, Any]) -> dict[str, Any]:
    """Return a cleaned copy of `patch` (only known keys) or raise ConfigError."""
    out: dict[str, Any] = {}
    for k, v in patch.items():
        if k not in DEFAULTS:
            raise ConfigError(f"unknown setting {k!r}")
        if k in INT_KEYS:
            try:
                n = int(v)
            except (TypeError, ValueError) as e:
                raise ConfigError(f"{k} must be an integer") from e
            if n < 0 or (k in ("cool_days", "cold_days", "idle_days", "inventory_minutes") and n < 1):
                raise ConfigError(f"{k} is out of range")
            out[k] = n
        elif k in LIST_KEYS:
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise ConfigError(f"{k} must be a list of strings")
            out[k] = [x.strip().lower() for x in v if x.strip()]
        else:
            try:
                f = float(v)
            except (TypeError, ValueError) as e:
                raise ConfigError(f"{k} must be a number") from e
            if f < 0:
                raise ConfigError(f"{k} must be >= 0")
            out[k] = f
    return out


def check_order(cfg: dict[str, Any]) -> None:
    if cfg["cool_days"] > cfg["cold_days"]:
        raise ConfigError("cool_days must be <= cold_days")


async def load(db: Any) -> dict[str, Any]:
    row = await db.fetchrow("SELECT config FROM dataset_heat_config WHERE id = 1")
    cfg = merge((row or {}).get("config") if isinstance((row or {}).get("config"), dict) else None)
    return cfg


async def save(db: Any, patch: dict[str, Any], actor: str | None) -> dict[str, Any]:
    from psycopg.types.json import Jsonb

    clean = validate(patch)
    row = await db.fetchrow("SELECT config FROM dataset_heat_config WHERE id = 1")
    stored = dict((row or {}).get("config") or {})
    stored.update(clean)
    check_order(merge(stored))
    await db.execute(
        "INSERT INTO dataset_heat_config (id, config, updated_by, updated_at) VALUES (1, %s, %s, now()) "
        "ON CONFLICT (id) DO UPDATE SET config = EXCLUDED.config, updated_by = EXCLUDED.updated_by, "
        "updated_at = now()",
        Jsonb(stored), actor,
    )
    return merge(stored)
