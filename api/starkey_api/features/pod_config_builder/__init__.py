"""Pod tenant config builder: sidecar YAML, compose or Helm values, saved configs (/api/v1/pod_config_builder)."""

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="pod_config_builder",
    title="Pod config builder",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    optional=["catalog_explorer", "pod_registry"],
)
