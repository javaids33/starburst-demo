"""bundle_import: promotion bundle import (verify, dry-run plan, secrets step, ordered apply, remote push).

Consumes the .skbundle format of bundle_export and the bundle_provider contract of core/bundles.py.
"""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="bundle_import",
    title="Promotion bundle import",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["bundle_export"],
    optional=["catalogs_admin", "environments"],
)
