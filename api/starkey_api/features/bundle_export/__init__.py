"""bundle_export: promotion bundle (.skbundle) export with built-in providers schemas / ddl / comments.

Registers the three built-in bundle providers and the 'bundle_export' service (verify). Other features
register their own bundle providers (see core/bundles.py). Signing key: env STARKEY_BUNDLE_KEY.
"""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .providers import BUILTIN
from .router import router
from .service import BundleExportService


async def startup(ctx) -> None:
    for cls in BUILTIN:
        p = cls()
        ctx.registry.register("bundle_provider", p.id, p)
    ctx.registry.register("service", "bundle_export", BundleExportService(ctx))


FEATURE = Feature(
    id="bundle_export",
    title="Promotion bundle export",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=startup,
    optional=["catalogs_admin", "environments", "managed_mv"],
)
