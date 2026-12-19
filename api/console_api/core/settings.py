"""Trino Console settings (env prefix CONSOLE_). Use `get_settings()`; it is cached."""

from __future__ import annotations

import logging
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger("console.settings")

# Documented DEV-ONLY Fernet key. A warning is logged whenever it is in use.
# Production must set CONSOLE_SECRET_KEY (generate with
# `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`).
DEV_SECRET_KEY = "c3RhcmtleS1kZXYtb25seS1zZWNyZXQta2V5LTAwMDA="


def _split(value: str) -> list[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONSOLE_", extra="ignore", case_sensitive=False)

    # --- frozen contract fields (api_core.md) ---
    database_url: str = "postgresql://console:console@localhost:5433/console"
    trino_host: str = "trino"
    trino_port: int = 8080
    trino_user: str = "console"
    public_trino_url: str = "http://localhost:8080"
    env: str = "dev"
    env_map: str = "console_dev=dev,console_prod=prod"
    admins: str = "admin"
    auth_mode: str = "header"  # header | session
    event_retention_days: int = 30
    store_plans: bool = True
    store_plans_min_wall_s: float = 0.0
    ingest_drop_sources: str = "console-healthcheck"
    internal_sources: str = "console-internal,console-healthcheck"
    secret_key: str = DEV_SECRET_KEY
    trino_reader_password: str = "trino_reader"
    smtp_host: str = "mailpit"
    smtp_port: int = 1025
    webhook_allowlist: str = ""
    disabled_features: str = ""

    # --- additive (api_core implementation details) ---
    s3_endpoint: str = "http://minio:9000"
    iceberg_rest_uri: str = "http://iceberg-rest:8181"
    # Postgres schema for feature tables; the Trino-facing schema is console_public
    # (or <db_schema>_public when db_schema is not 'console', used by tests/scratch runs).
    db_schema: str = "console"
    db_pool_min: int = 1
    db_pool_max: int = 10
    db_connect_timeout_s: float = 60.0
    trino_reader_role: str = "trino_reader"
    events_max_body_mb: int = 32
    max_body_mb: int = 64

    # --- parsed helpers ---
    @property
    def admins_list(self) -> list[str]:
        return _split(self.admins)

    @property
    def disabled_features_list(self) -> list[str]:
        return _split(self.disabled_features)

    @property
    def ingest_drop_sources_list(self) -> list[str]:
        return _split(self.ingest_drop_sources)

    @property
    def internal_sources_list(self) -> list[str]:
        return _split(self.internal_sources)

    @property
    def webhook_allowlist_list(self) -> list[str]:
        return _split(self.webhook_allowlist)

    @property
    def env_map_dict(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for part in _split(self.env_map):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    @property
    def trino_url(self) -> str:
        return f"http://{self.trino_host}:{self.trino_port}"

    @property
    def uses_dev_secret(self) -> bool:
        return self.secret_key == DEV_SECRET_KEY

    def fernet(self):
        """Fernet for encrypting secrets at rest (logs a warning on the dev key)."""
        from cryptography.fernet import Fernet

        if self.uses_dev_secret:
            log.warning("CONSOLE_SECRET_KEY is the documented dev default; set a real key outside dev")
        return Fernet(self.secret_key.encode())


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.uses_dev_secret:
        log.warning("CONSOLE_SECRET_KEY not set: using the documented dev default key")
    return s
