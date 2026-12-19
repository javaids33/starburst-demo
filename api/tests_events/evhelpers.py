"""Shared helpers for api_events tests (importable under --import-mode=importlib, unlike conftest)."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any


def make_settings(**kw: Any) -> SimpleNamespace:
    base = dict(
        env="dev", env_map="starkey_dev=dev,starkey_prod=prod", ingest_drop_sources="starkey-healthcheck",
        internal_sources="starkey-internal,starkey-healthcheck", store_plans=True,
        store_plans_min_wall_s=0.0, event_retention_days=30,
    )
    base.update(kw)
    return SimpleNamespace(**base)
