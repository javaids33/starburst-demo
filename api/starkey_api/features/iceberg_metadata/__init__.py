"""Iceberg metadata browser: snapshots, files, partitions, history, manifests, refs, properties, summary."""

from starkey_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="iceberg_metadata",
    title="Iceberg metadata",
    router=router,
    migrations_dir=None,
)
